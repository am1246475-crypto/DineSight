#!/usr/bin/env python3
"""staff.py - staff vs customer classification (CV-1).

Does NOT change Contract 1 (detect) or Contract 2 (Tracker).
It takes the Tracker output and adds `is_staff` to every track:

    tracks = tracker.update(detections, frame)
    tracks = staff_clf.update(tracks, frame, t)   # t = seconds (video time)

A track is marked staff when EITHER of these becomes true:

  * it spends at least `zone_dwell_s` seconds inside the staff-only zone
    (and at least `zone_min_visits` separate confirmed visits), OR
  * its deep-ReID feature matches a feature captured from zone-confirmed staff
    (this is what keeps a returning waiter "staff" across a new track id), OR
  * its torso matches the calibrated uniform colour strongly and consistently, OR
  * its torso matches a uniform learned from zone-confirmed staff AND that
    appearance is more like the staff gallery than the customer gallery.

Once a track is staff it is latched: walking out of the zone does NOT remove the
label. The label is remembered even when the tracker loses the person for a
while. This is what makes a waiter who serves the dining room stay "staff".

The sticky label has one safety valve: if the same track id suddenly shows a
completely different ReID feature for `identity_release_s` seconds (a tracker id
swap), the label is released so a customer cannot inherit a waiter's identity.

Why the previous version failed:
  * it used zone_ratio = zone_time / LIFETIME. A waiter who leaves the kitchen
    makes the denominator grow forever, so the score falls and the label flips.
  * any customer standing in the zone for min_seconds had ratio ~1 -> staff.
  * a 25% colour match with no blob check let patterns/background/skin pass.
  * state was deleted after 60 s and keyed only by track_id, so a new id after
    an occlusion lost the classification.
  * black/white/grey uniforms cannot be expressed as an HSV hue range at all.
  * the colour rule ignored the customer zone, so queueing customers wearing the
    right colour were marked staff.
  * the learned gallery was one-sided: learning a black uniform made every
    black-clad customer staff (their torso histogram is identical). It now also
    learns customer appearances and requires a positive margin.
  * a tracker id swap silently transferred the sticky label to another person.

Black, white and grey uniforms are handled by (a) the zone, (b) the tracker's
deep-ReID feature when available, and (c) the learned gallery for chromatic
uniforms. Achromatic colour transfer is off by default (`--staff-learn-achromatic`)
because a black/white/grey histogram is identical for every person wearing that
colour; enable it only when a customer zone supplies negative evidence.
When staff and customers genuinely dress identically the appearance evidence is
ambiguous; the classifier then abstains and relies on the staff zone instead of
guessing.

Tools:
    python staff.py --draw-zone hall.jpg      # click polygon points -> prints --staff-zone value
    python staff.py --pick-color hall.jpg     # drag a box on a uniform -> prints --uniform value
    python staff.py --selftest                # synthetic checks (needs numpy + opencv)

Configuration advice:
  * Draw `--staff-zone` around an area customers never enter (behind the bar /
    kitchen door), not the whole counter.
  * If the staff zone must overlap the customer queue, draw that queue area as
    `--customer-zone`; presence there never counts as staff-zone evidence.
  * For an ambiguous zone, raise `--staff-zone-visits 2` or `--staff-zone-dwell`.

Limits (be honest in the defense):
  * This is appearance/behaviour evidence, not a trained uniform classifier.
  * If customers routinely wear exactly the same plain uniform, colour evidence
    is ambiguous and the classifier abstains (`learn_margin`); configure a
    customer zone and rely on the staff zone for those people.
  * Deep-ReID transfer needs `--with-reid` on the pipeline and a dataset/scene
    where the tracker's embeddings separate people.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field

import numpy as np

try:
    import cv2
except ImportError:  # only needed for colour sampling and the GUI tools
    cv2 = None

Point = tuple[float, float]


# --------------------------------------------------------------------------- zone
def parse_polygon(text: str) -> list[Point]:
    """'0.6,0.4;1.0,0.4;1.0,1.0;0.6,1.0' -> [(x, y), ...] normalized 0..1."""
    pts: list[Point] = []
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        x_s, y_s = chunk.split(",")
        x, y = float(x_s), float(y_s)
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError(f"polygon point out of 0..1 range: {chunk}")
        pts.append((x, y))
    if len(pts) < 3:
        raise ValueError("polygon needs at least 3 points")
    return pts


def point_in_polygon(pt: Point, poly: list[Point]) -> bool:
    x, y = pt
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


# ------------------------------------------------------------------------- color
@dataclass(frozen=True)
class UniformColor:
    """HSV range in OpenCV units (H 0-179). h_lo > h_hi means the range wraps (red)."""

    h_lo: int
    h_hi: int
    s_min: int = 80
    v_min: int = 50

    @classmethod
    def parse(cls, text: str) -> "UniformColor":
        parts = [int(p) for p in text.split(",")]
        if len(parts) != 4:
            raise ValueError("--uniform expects h_lo,h_hi,s_min,v_min")
        return cls(*parts)

    def mask(self, hsv: np.ndarray) -> np.ndarray:
        h = hsv[..., 0]
        sv = (hsv[..., 1] >= self.s_min) & (hsv[..., 2] >= self.v_min)
        if self.h_lo <= self.h_hi:
            hm = (h >= self.h_lo) & (h <= self.h_hi)
        else:
            hm = (h >= self.h_lo) | (h <= self.h_hi)
        return sv & hm


def _torso_roi(
    frame: np.ndarray,
    bbox,
    x_lo: float = 0.16,
    x_hi: float = 0.84,
    y_lo: float = 0.14,
    y_hi: float = 0.62,
    min_side: int = 8,
):
    """Crop the central torso (excludes most head, arms, legs and background)."""
    fh, fw = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    w, h = x2 - x1, y2 - y1
    if w <= 0 or h <= 0:
        return None
    tx1 = int(max(0, x1 + x_lo * w))
    tx2 = int(min(fw, x2 - (1.0 - x_hi) * w))
    ty1 = int(max(0, y1 + y_lo * h))
    ty2 = int(min(fh, y1 + y_hi * h))
    if tx2 - tx1 < min_side or ty2 - ty1 < min_side:
        return None
    return tx1, ty1, tx2, ty2


def uniform_fraction(frame: np.ndarray, bbox, uniform: UniformColor) -> float | None:
    """Fraction of the torso covered by the LARGEST connected uniform blob.

    Using the largest blob instead of the raw pixel fraction is important: a
    striped/patterned customer shirt, skin or background can contain many
    matching pixels without being a uniform.
    """
    if cv2 is None:
        raise RuntimeError("opencv is required for colour sampling")
    roi = _torso_roi(frame, bbox)
    if roi is None:
        return None
    tx1, ty1, tx2, ty2 = roi
    crop = frame[ty1:ty2, tx1:tx2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = uniform.mask(hsv).astype(np.uint8)
    area = int(mask.size)
    if area == 0:
        return 0.0
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, _labels, stats, _centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return 0.0
    largest = int(stats[1:, cv2.CC_STAT_AREA].max())
    return float(largest) / float(area)


def _torso_histogram(frame: np.ndarray, bbox, bins: tuple[int, int, int] = (12, 8, 8)):
    """Normalized 3-D HSV histogram of the torso, used for the learned gallery."""
    if cv2 is None:
        raise RuntimeError("opencv is required for appearance sampling")
    roi = _torso_roi(frame, bbox)
    if roi is None:
        return None
    tx1, ty1, tx2, ty2 = roi
    hsv = cv2.cvtColor(frame[ty1:ty2, tx1:tx2], cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist(
        [hsv], [0, 1, 2], None, list(bins), [0, 180, 0, 256, 0, 256]
    ).reshape(-1)
    hist = hist.astype(np.float32)
    norm = float(np.linalg.norm(hist))
    return hist / norm if norm > 0 else None


def _hist_concentration(hist: np.ndarray | None) -> float:
    """How concentrated the colour histogram is (plain uniform -> high)."""
    if hist is None or hist.size == 0:
        return 0.0
    k = min(8, hist.size)
    return float(np.sort(hist)[-k:].sum())


def _hist_saturation(hist: np.ndarray | None, bins: tuple[int, int, int] = (12, 8, 8)) -> float:
    """Mean saturation (0-255) of a normalized HSV histogram.

    Black, white and grey uniforms have almost no saturation. Their colour
    histogram is therefore not discriminative between staff and customers, so
    learned colour transfer is disabled for them by default.
    """
    if hist is None or hist.size == 0:
        return 0.0
    grid = hist.reshape(bins)
    sat = grid.sum(axis=(0, 2))
    total = float(sat.sum())
    if total <= 0:
        return 0.0
    centers = (np.arange(bins[1], dtype=np.float32) + 0.5) * (256.0 / bins[1])
    return float((sat * centers).sum() / total)


def _normalized(vec: np.ndarray, fallback: np.ndarray | None = None) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 0:
        return fallback if fallback is not None else vec
    return (vec / norm).astype(np.float32)


# -------------------------------------------------------------------- classifier
@dataclass
class _State:
    last_t: float | None = None
    total_s: float = 0.0
    zone_s: float = 0.0
    zone_visits: int = 0
    zone_streak_s: float = 0.0
    visit_pending: bool = False
    in_zone: bool = False
    last_sample_t: float | None = None
    hist: np.ndarray | None = None
    concentration: float = 0.0
    saturation: float = 0.0
    last_similarity: float = 0.0
    last_color_hit: bool = False
    color_samples: list = field(default_factory=list)   # (t, blob fraction)
    learn_samples: list = field(default_factory=list)   # (t, similarity)
    last_evidence_t: float | None = None
    is_staff: bool = False
    staff_source: str | None = None
    released: bool = False

    # Identity continuity / guard.
    feature: np.ndarray | None = None
    current_feature: np.ndarray | None = None
    feature_type: str | None = None
    latch_feature: np.ndarray | None = None
    identity_diverged_s: float = 0.0


@dataclass
class StaffClassifier:
    staff_zone: list[Point] | None = None
    customer_zone: list[Point] | None = None
    uniform: UniformColor | None = None

    min_seconds: float = 2.0
    """How long a track must be observed before ANY decision is made."""

    zone_dwell_s: float = 3.0
    """Seconds inside the staff-only zone required to mark someone as staff."""

    zone_min_visits: int = 1
    """Separate confirmed zone visits required (raise to 2 for ambiguous zones)."""

    zone_visit_confirm_s: float = 0.5
    """A continuous stay this long counts as one visit (ignores bbox flicker)."""

    uniform_ratio: float = 0.6
    """Fraction of colour samples that must look like the uniform."""

    uniform_frame_thresh: float = 0.30
    """Largest uniform blob must cover this fraction of the torso in one frame."""

    uniform_avg_thresh: float = 0.35
    """Average largest-blob fraction over the samples."""

    uniform_min_samples: int = 6
    """Minimum colour samples before the colour rule can fire."""

    sample_every_s: float = 0.2
    """Appearance/colour sampling interval (seconds of video/stream time)."""

    evidence_window_s: float = 6.0
    """Colour/learned ratios are computed over this recent window, not lifetime.

    A lifetime ratio is the bug the first rewrite fixed for the zone: once a
    track collects enough matches it can never fall below the threshold again,
    even after the person's appearance changes (or the tracker swaps the id).
    """

    learn_uniform: bool = True
    """Learn torso appearance from zone-confirmed staff and match new tracks."""

    learn_similarity: float = 0.85
    """Cosine similarity to a learned uniform required for a match."""

    learn_min_samples: int = 8
    """Samples required before the learned rule can fire."""

    learn_ratio: float = 0.75
    """Fraction of learned-gallery samples that must exceed learn_similarity."""

    learn_concentration: float = 0.30
    """Reject very patterned torsos from learned matching."""

    learn_achromatic: bool = False
    """Allow learned colour transfer for black/white/grey uniforms.

    Off by default: an achromatic torso histogram is nearly identical for every
    person wearing that colour, so transfer would label customers as staff.
    Those uniforms are handled by the staff zone, sticky state and deep-ReID
    identity instead. Turn on only with a reliable customer zone.
    """

    learn_min_saturation: float = 60.0
    """Mean torso saturation above which a learned colour is considered chromatic."""

    learn_margin: float = 0.04
    """Staff appearance must beat the best customer appearance by this margin."""

    learn_negatives: bool = True
    """Learn customer torsos from the customer zone to veto ambiguous matches."""

    negative_min_s: float = 1.0
    """Seconds a customer-zone track is observed before it becomes a negative."""

    max_negative_gallery: int = 64

    # ---- identity continuity (deep-ReID feature supplied by CV-2)
    use_identity: bool = True
    """Match the tracker's deep-ReID feature against zone-confirmed staff."""

    identity_similarity: float = 0.72
    """Cosine similarity required to inherit a staff identity."""

    identity_margin: float = 0.04
    """Identity must beat the closest customer feature by this margin."""

    identity_guard: bool = True
    """Release a sticky label when the track's identity visibly changes."""

    identity_release_similarity: float = 0.35
    """Similarity below which a track is considered a different person."""

    identity_release_s: float = 2.0
    """How long the appearance must diverge before the label is released."""

    max_gap_s: float = 5.0
    """A larger time jump is not accumulated (frame-skip / slow inference / lost frames)."""

    forget_after_s: float = 60.0
    """Drop non-staff state after this many seconds without a detection."""

    staff_memory_s: float = 3600.0
    """Keep a locked staff state this long, even while the track is missing."""

    sticky: bool = True
    """Once staff, stay staff for the lifetime of the track (recommended)."""

    release_after_s: float = 8.0
    """Only used when sticky=False: release after this long without evidence."""

    max_gallery: int = 32
    debug: bool = False

    _states: dict = field(default_factory=dict, repr=False)
    _gallery: list = field(default_factory=list, repr=False)
    _staff_features: list = field(default_factory=list, repr=False)
    _negative_gallery: list = field(default_factory=list, repr=False)
    _negative_features: list = field(default_factory=list, repr=False)
    _negative_owners: dict = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------- gallery
    def _gallery_similarity(self, hist: np.ndarray | None) -> float:
        if hist is None or not self._gallery:
            return 0.0
        return max(float(np.dot(hist, g)) for g in self._gallery)

    def _add_to_gallery(self, hist: np.ndarray | None) -> None:
        if hist is None or hist.size == 0:
            return
        # Do not add the same uniform over and over.
        if self._gallery and self._gallery_similarity(hist) >= 0.97:
            return
        self._gallery.append(hist.astype(np.float32).copy())
        if len(self._gallery) > self.max_gallery:
            self._gallery.pop(0)

    # ---------------------------------------------------- identity gallery
    def _feature_similarity(self, feature: np.ndarray | None) -> float:
        if feature is None or not self._staff_features:
            return 0.0
        f = _normalized(np.asarray(feature, dtype=np.float32))
        return max(float(np.dot(f, g)) for g in self._staff_features)

    def _add_staff_feature(self, feature: np.ndarray | None) -> None:
        if feature is None:
            return
        f = _normalized(np.asarray(feature, dtype=np.float32))
        if f.size == 0:
            return
        if self._staff_features and self._feature_similarity(f) >= 0.997:
            return
        self._staff_features.append(f)
        if len(self._staff_features) > self.max_gallery:
            self._staff_features.pop(0)

    # ---------------------------------------------------- negative gallery
    def _negative_similarity(self, hist: np.ndarray | None) -> float:
        if hist is None or not self._negative_gallery:
            return 0.0
        return max(float(np.dot(hist, g)) for g in self._negative_gallery)

    def _negative_feature_similarity(self, feature: np.ndarray | None) -> float:
        if feature is None or not self._negative_features:
            return 0.0
        f = _normalized(np.asarray(feature, dtype=np.float32))
        return max(float(np.dot(f, g)) for g in self._negative_features)

    def _add_negative(self, hist: np.ndarray | None, track_id) -> None:
        if hist is None or hist.size == 0:
            return
        h = _normalized(np.asarray(hist, dtype=np.float32))
        if self._negative_gallery and self._negative_similarity(h) >= 0.995:
            return
        entry = h.copy()
        self._negative_gallery.append(entry)
        self._negative_owners.setdefault(track_id, {"hist": [], "feature": []})[
            "hist"
        ].append(entry)
        if len(self._negative_gallery) > self.max_negative_gallery:
            self._negative_gallery.pop(0)

    def _add_negative_feature(self, feature: np.ndarray | None, track_id) -> None:
        if feature is None:
            return
        f = _normalized(np.asarray(feature, dtype=np.float32))
        if f.size == 0:
            return
        if self._negative_features and self._negative_feature_similarity(f) >= 0.995:
            return
        entry = f.copy()
        self._negative_features.append(entry)
        self._negative_owners.setdefault(track_id, {"hist": [], "feature": []})[
            "feature"
        ].append(entry)
        if len(self._negative_features) > self.max_negative_gallery:
            self._negative_features.pop(0)

    def _drop_negatives(self, track_id) -> None:
        """A track that becomes staff must not remain a customer negative."""
        owned = self._negative_owners.pop(track_id, None)
        if not owned:
            return
        hist_ids = {id(h) for h in owned["hist"]}
        feat_ids = {id(f) for f in owned["feature"]}
        if hist_ids:
            self._negative_gallery = [
                g for g in self._negative_gallery if id(g) not in hist_ids
            ]
        if feat_ids:
            self._negative_features = [
                g for g in self._negative_features if id(g) not in feat_ids
            ]

    # -------------------------------------------------------------- update
    def update(self, tracks: list[dict], frame: np.ndarray, t: float) -> list[dict]:
        fh, fw = frame.shape[:2]
        out = []
        for tr in tracks:
            tid = tr["track_id"]
            st = self._states.setdefault(tid, _State())
            dt = 0.0 if st.last_t is None else t - st.last_t
            if dt < 0 or dt > self.max_gap_s:
                dt = 0.0
            st.last_t = t
            st.total_s += dt

            x1, y1, x2, y2 = tr["bbox"]
            foot = (((x1 + x2) / 2) / fw, y2 / fh)
            in_staff_zone = self.staff_zone is not None and point_in_polygon(foot, self.staff_zone)
            in_customer_zone = self.customer_zone is not None and point_in_polygon(foot, self.customer_zone)
            zone_evidence = in_staff_zone and not in_customer_zone

            # Deep-ReID feature supplied by CV-2 (only when the real encoder ran).
            raw_feature = tr.get("feature")
            if tr.get("feature_type") == "reid" and raw_feature is not None:
                cand = np.asarray(raw_feature, dtype=np.float32).reshape(-1)
                if cand.size and np.all(np.isfinite(cand)):
                    st.feature = _normalized(cand)
                    st.feature_type = "reid"
            raw_current = tr.get("feature_raw")
            if tr.get("feature_type") == "reid" and raw_current is not None:
                cand = np.asarray(raw_current, dtype=np.float32).reshape(-1)
                if cand.size and np.all(np.isfinite(cand)):
                    st.current_feature = _normalized(cand)

            # --- zone dwell / visits (not a lifetime ratio!)
            if zone_evidence:
                if not st.in_zone:
                    st.zone_streak_s = 0.0
                    st.visit_pending = True
                st.in_zone = True
                st.zone_streak_s += dt
                st.zone_s += dt
                if st.visit_pending and st.zone_streak_s >= self.zone_visit_confirm_s:
                    st.zone_visits += 1
                    st.visit_pending = False
                st.last_evidence_t = t
            else:
                st.in_zone = False
                st.zone_streak_s = 0.0
                st.visit_pending = False

            # --- appearance / colour sampling (throttled)
            sample = st.last_sample_t is None or (t - st.last_sample_t) >= self.sample_every_s
            color_hit = False
            similarity = 0.0
            if sample:
                st.last_sample_t = t

                hist = _torso_histogram(frame, tr["bbox"])
                if hist is not None:
                    st.hist = hist if st.hist is None else _normalized(
                        0.8 * st.hist + 0.2 * hist, fallback=hist
                    )
                    st.concentration = _hist_concentration(st.hist)
                    st.saturation = _hist_saturation(st.hist)
                    similarity = self._gallery_similarity(st.hist)
                    st.last_similarity = similarity
                    if self._gallery:
                        st.learn_samples.append((t, similarity))

                if self.uniform is not None:
                    frac = uniform_fraction(frame, tr["bbox"], self.uniform)
                    if frac is not None:
                        st.color_samples.append((t, frac))
                        color_hit = frac >= self.uniform_frame_thresh
                        st.last_color_hit = color_hit

                # Customer-zone tracks are the negative class: their appearance
                # teaches the gallery what "customer" looks like. This is what
                # stops a black uniform from matching every black-clad customer.
                if (
                    self.learn_negatives
                    and self.customer_zone is not None
                    and in_customer_zone
                    and not st.is_staff
                    and st.total_s >= self.negative_min_s
                    and st.hist is not None
                    and st.concentration >= self.learn_concentration
                ):
                    self._add_negative(st.hist, tid)
                    if st.feature_type == "reid":
                        self._add_negative_feature(st.feature, tid)

            if color_hit:
                st.last_evidence_t = t

            # --- recent evidence window (never lifetime ratios)
            cutoff = t - self.evidence_window_s
            if st.color_samples and st.color_samples[0][0] < cutoff:
                st.color_samples = [s for s in st.color_samples if s[0] >= cutoff]
            if st.learn_samples and st.learn_samples[0][0] < cutoff:
                st.learn_samples = [s for s in st.learn_samples if s[0] >= cutoff]

            color_n = len(st.color_samples)
            learn_n = len(st.learn_samples)
            color_ratio = (
                sum(1 for _, f in st.color_samples if f >= self.uniform_frame_thresh)
                / color_n
                if color_n else 0.0
            )
            color_avg = (
                sum(f for _, f in st.color_samples) / color_n if color_n else 0.0
            )
            learn_ratio = (
                sum(1 for _, s in st.learn_samples if s >= self.learn_similarity)
                / learn_n
                if learn_n else 0.0
            )
            similarity = st.last_similarity

            id_similarity = (
                self._feature_similarity(st.feature)
                if st.feature_type == "reid"
                else 0.0
            )
            id_negative_similarity = (
                self._negative_feature_similarity(st.feature)
                if st.feature_type == "reid"
                else 0.0
            )
            negative_similarity = self._negative_similarity(st.hist)

            by_zone = (
                self.staff_zone is not None
                and st.zone_s >= self.zone_dwell_s
                and st.zone_visits >= self.zone_min_visits
            )
            by_color = (
                self.uniform is not None
                and not in_customer_zone
                and st.last_color_hit
                and color_n >= self.uniform_min_samples
                and color_ratio >= self.uniform_ratio
                and color_avg >= self.uniform_avg_thresh
            )
            by_identity = (
                self.use_identity
                and st.feature_type == "reid"
                and bool(self._staff_features)
                and not in_customer_zone
                and id_similarity >= self.identity_similarity
                and (id_similarity - id_negative_similarity) >= self.identity_margin
            )
            by_learn = (
                self.learn_uniform
                and bool(self._gallery)
                and not in_customer_zone
                and learn_n >= self.learn_min_samples
                and learn_ratio >= self.learn_ratio
                and st.concentration >= self.learn_concentration
                and (self.learn_achromatic or st.saturation >= self.learn_min_saturation)
                and similarity >= self.learn_similarity
                and (similarity - negative_similarity) >= self.learn_margin
            )

            # In sticky mode the cumulative evidence is enough, EXCEPT after an
            # explicit release (identity swap): then the person must show
            # current zone evidence again, otherwise the old zone seconds would
            # re-latch the new person immediately.
            zone_lock = (
                by_zone
                if (self.sticky and not st.released)
                else (by_zone and zone_evidence)
            )
            identity_lock = by_identity and (self.sticky or not st.released)
            learn_lock = by_learn and (self.sticky or not st.released)

            # --- decision
            if st.total_s >= self.min_seconds:
                if not st.is_staff:
                    source = None
                    if zone_lock:
                        source = "zone"
                    elif identity_lock:
                        source = "identity"
                    elif by_color:
                        source = "uniform"
                    elif learn_lock:
                        source = "learned"
                    if source is not None:
                        st.is_staff = True
                        st.staff_source = source
                        st.released = False
                        st.identity_diverged_s = 0.0
                        if st.feature_type == "reid" and st.feature is not None:
                            st.latch_feature = st.feature.copy()
                            self._add_staff_feature(st.feature)
                        else:
                            st.latch_feature = None
                        # Only colour/zone confirmations carry uniform colour
                        # evidence. An identity match may look different under
                        # new lighting and must not pollute the colour gallery.
                        if source in ("zone", "uniform"):
                            self._add_to_gallery(st.hist)
                        self._drop_negatives(tid)
                        if self.debug:
                            print(
                                f"[staff] track {tid}: STAFF via {source} "
                                f"(zone_s={st.zone_s:.1f}, zone_visits={st.zone_visits}, "
                                f"colour={color_ratio:.2f}, similarity={similarity:.2f}, "
                                f"id={id_similarity:.2f}, neg={negative_similarity:.2f}, "
                                f"sat={st.saturation:.0f})"
                            )
                elif not self.sticky:
                    last_ev = st.last_evidence_t if st.last_evidence_t is not None else t
                    if t - last_ev > self.release_after_s:
                        st.is_staff = False
                        st.staff_source = None
                        st.latch_feature = None
                        st.released = True
                        if self.debug:
                            print(f"[staff] track {tid}: released (no evidence for {self.release_after_s:.1f}s)")

            # --- identity guard: a tracker id swap must not hand a customer the
            # previous person's sticky staff label.
            if (
                st.is_staff
                and self.sticky
                and self.identity_guard
                and st.latch_feature is not None
                and (st.current_feature is not None or st.feature is not None)
                and st.feature_type == "reid"
            ):
                guard_feature = (
                    st.current_feature
                    if st.current_feature is not None
                    else st.feature
                )
                keep_similarity = float(
                    np.dot(_normalized(guard_feature), st.latch_feature)
                )
                if keep_similarity < self.identity_release_similarity:
                    st.identity_diverged_s += dt
                else:
                    st.identity_diverged_s = 0.0
                if st.identity_diverged_s >= self.identity_release_s:
                    st.is_staff = False
                    st.staff_source = None
                    st.latch_feature = None
                    st.identity_diverged_s = 0.0
                    st.released = True
                    if self.debug:
                        print(
                            f"[staff] track {tid}: released "
                            f"(identity changed, keep_sim={keep_similarity:.2f})"
                        )

            new = dict(tr)
            new["is_staff"] = st.is_staff
            new["staff_source"] = st.staff_source
            new["staff_zone_s"] = round(st.zone_s, 2)
            new["staff_color_ratio"] = round(color_ratio, 3)
            new["staff_similarity"] = round(similarity, 3)
            new["staff_negative_similarity"] = round(negative_similarity, 3)
            new["staff_identity_similarity"] = round(id_similarity, 3)
            out.append(new)

        # Keep locked staff states much longer: the tracker may lose the person
        # for a while and a new/old id must still come back as staff.
        stale = []
        for k, s in self._states.items():
            if s.last_t is None:
                continue
            limit = self.staff_memory_s if s.is_staff else self.forget_after_s
            if s.last_t < t - limit:
                stale.append(k)
        for k in stale:
            del self._states[k]
        return out


def annotate(
    frame: np.ndarray,
    tracks: list[dict],
    zone: list[Point] | None = None,
    customer_zone: list[Point] | None = None,
) -> np.ndarray:
    """For --show: staff = orange, customer = green, zones outlined."""
    fh, fw = frame.shape[:2]
    if zone:
        poly = np.array([(int(x * fw), int(y * fh)) for x, y in zone], np.int32)
        cv2.polylines(frame, [poly], True, (0, 255, 255), 2)
    if customer_zone:
        poly = np.array([(int(x * fw), int(y * fh)) for x, y in customer_zone], np.int32)
        cv2.polylines(frame, [poly], True, (255, 200, 0), 2)
    for tr in tracks:
        x1, y1, x2, y2 = map(int, tr["bbox"])
        staff = tr.get("is_staff", False)
        color = (0, 140, 255) if staff else (0, 200, 0)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        label = str(tr["track_id"])
        if staff:
            source = tr.get("staff_source")
            label += " STAFF" + (f" [{source}]" if source else "")
            sim = tr.get("staff_similarity", 0.0)
            if source == "learned":
                label += f" {sim:.2f}"
        cv2.putText(
            frame,
            label,
            (x1, max(12, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            1,
        )
    return frame


# ------------------------------------------------------------------------- tools
def cmd_draw_zone(path: str) -> int:
    img = cv2.imread(path)
    if img is None:
        print(f"cannot read image: {path}", file=sys.stderr)
        return 1
    h, w = img.shape[:2]
    pts: list[tuple[int, int]] = []

    def on_mouse(ev, x, y, flags, param):
        if ev == cv2.EVENT_LBUTTONDOWN:
            pts.append((x, y))

    cv2.namedWindow("zone")
    cv2.setMouseCallback("zone", on_mouse)
    print("click = add point | z = undo | Enter = done | q/Esc = cancel")
    while True:
        view = img.copy()
        for p in pts:
            cv2.circle(view, p, 4, (0, 255, 255), -1)
        if len(pts) > 1:
            cv2.polylines(view, [np.array(pts, np.int32)], len(pts) > 2, (0, 255, 255), 2)
        cv2.imshow("zone", view)
        k = cv2.waitKey(30) & 0xFF
        if k == ord("z") and pts:
            pts.pop()
        elif k in (13, 10):
            break
        elif k in (27, ord("q")):
            cv2.destroyAllWindows()
            return 1
    cv2.destroyAllWindows()
    if len(pts) < 3:
        print("need at least 3 points", file=sys.stderr)
        return 1
    value = ";".join(f"{round(x / w, 4)},{round(y / h, 4)}" for x, y in pts)
    print(f'--staff-zone "{value}"')
    print('# draw the customer queue separately and pass it as --customer-zone')
    return 0


def cmd_pick_color(path: str) -> int:
    img = cv2.imread(path)
    if img is None:
        print(f"cannot read image: {path}", file=sys.stderr)
        return 1
    x, y, w, h = map(int, cv2.selectROI("pick uniform (drag, then Enter)", img, showCrosshair=False))
    cv2.destroyAllWindows()
    if w * h == 0:
        print("no region selected", file=sys.stderr)
        return 1
    hsv = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    keep = hsv[(hsv[:, 1] >= 40) & (hsv[:, 2] >= 40)]
    if len(keep) < 50:
        print(
            "Almost no coloured pixels: a white/black/gray uniform cannot be "
            "described by a hue range. Use --staff-zone; the learned gallery "
            "will recognise the uniform outside the zone.",
            file=sys.stderr,
        )
        return 1
    hue = keep[:, 0].astype(int)
    med = int(np.median(hue))
    shift = 90 if (med < 15 or med > 165) else 0  # handle red wrap-around
    hs = (hue + shift) % 180
    lo, hi = np.percentile(hs, [5, 95])
    h_lo = int((lo - shift - 5) % 180)
    h_hi = int((hi - shift + 5) % 180)
    s_min = max(0, int(np.percentile(keep[:, 1], 5)) - 20)
    v_min = max(0, int(np.percentile(keep[:, 2], 5)) - 20)
    print(f'--uniform "{h_lo},{h_hi},{s_min},{v_min}"')
    print("Check it on a few customers' photos too: if their clothes match, narrow the range.")
    return 0


# ---------------------------------------------------------------------- selftest
def selftest() -> int:
    W, H, fps = 640, 360, 10
    zone = parse_polygon("0.55,0.30;1.0,0.30;1.0,1.0;0.55,1.0")
    counter = parse_polygon("0.55,0.70;0.72,0.70;0.72,1.0;0.55,1.0")
    assert point_in_polygon((0.85, 0.8), zone)
    assert point_in_polygon((0.65, 0.8), counter)
    assert not point_in_polygon((0.2, 0.8), zone)

    uni = UniformColor.parse("170,10,120,80")  # red, wraps around 0
    clf = StaffClassifier(
        staff_zone=zone,
        customer_zone=counter,
        uniform=uni,
        min_seconds=2.0,
        learn_achromatic=True,  # exercised below; off by default for safety
    )
    gray, red = (120, 120, 120), (0, 0, 200)  # BGR
    black = (10, 10, 10)

    staff_in_zone = [520, 150, 570, 300]
    staff_outside = [100, 150, 150, 300]
    counter_customer = [410, 150, 460, 300]
    customer_outside = [200, 150, 250, 300]

    def run(track_id: int, bbox, color, i: int):
        frame = np.zeros((H, W, 3), np.uint8)
        frame[bbox[1]:bbox[3], bbox[0]:bbox[2]] = color
        return clf.update([{"track_id": track_id, "bbox": bbox, "conf": 0.9}], frame, i / fps)

    out = {}
    for i in range(100):  # 10 seconds
        frame = np.zeros((H, W, 3), np.uint8)
        persons = {}

        # A: black-uniformed staff behind the counter, leaves after 4 s
        d_box = staff_in_zone if i < 40 else staff_outside
        persons[1] = (d_box, black)
        # B: customer permanently queuing at the counter (overlaps staff zone)
        persons[2] = (counter_customer, gray)
        # C: red-uniformed staff outside the zone
        persons[3] = (customer_outside, red)
        # D: customer crossing the zone quickly (2 s)
        e_box = [450, 150, 500, 300] if i < 20 else [330, 150, 380, 300]
        persons[4] = (e_box, gray)
        # E: another black-uniformed person outside the zone, recognised after A
        persons[5] = ([260, 150, 310, 300], black)

        for tid, (b, col) in persons.items():
            frame[b[1]:b[3], b[0]:b[2]] = col
        tracks = [{"track_id": tid, "bbox": b, "conf": 0.9} for tid, (b, _) in persons.items()]
        res = clf.update(tracks, frame, i / fps)
        out = {r["track_id"]: r["is_staff"] for r in res}
        if i == 15:  # 1.5 s
            assert not any(out.values()), "must not decide before min_seconds"

    assert out[1] is True, "staff must stay staff after leaving the zone"
    assert out[2] is False, "customer at the counter must not be staff"
    assert out[3] is True, "red uniform outside the zone must be staff"
    assert out[4] is False, "brief zone crossing must not be staff"
    assert out[5] is True, "learned black uniform must transfer to a new track"

    # Safety default: achromatic colour transfer is off, so another black-clad
    # person outside the zone must not inherit the staff label by colour.
    safe = StaffClassifier(staff_zone=zone, min_seconds=2.0)
    safe_out = {}
    for i in range(100):
        frame = np.zeros((H, W, 3), np.uint8)
        persons = {
            1: (staff_in_zone if i < 40 else staff_outside, black),
            2: ([260, 150, 310, 300], black),
        }
        for tid, (b, col) in persons.items():
            frame[b[1]:b[3], b[0]:b[2]] = col
        tracks = [
            {"track_id": tid, "bbox": b, "conf": 0.9}
            for tid, (b, _) in persons.items()
        ]
        safe_out = {
            r["track_id"]: r["is_staff"]
            for r in safe.update(tracks, frame, i / fps)
        }
    assert safe_out[1] is True
    assert safe_out[2] is False, "achromatic colour transfer must be off by default"
    print("selftest OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--selftest", action="store_true")
    g.add_argument("--draw-zone", metavar="IMAGE")
    g.add_argument("--pick-color", metavar="IMAGE")
    a = ap.parse_args()
    if cv2 is None:
        print("opencv-python is required", file=sys.stderr)
        return 1
    if a.selftest:
        return selftest()
    if a.draw_zone:
        return cmd_draw_zone(a.draw_zone)
    return cmd_pick_color(a.pick_color)


if __name__ == "__main__":
    sys.exit(main())
