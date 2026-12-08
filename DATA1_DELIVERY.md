# Data-1 Delivery Report

## Scope
Database architecture, migrations, connection management, data integrity, and reliable event persistence for DineSight.

## Implemented
- Numbered migrations 000–005.
- Event Schema v2 and Kafka message idempotency.
- Cameras, floor plans, restaurant tables, and table sessions.
- Reservations with database-level overlap prevention.
- Reservation audit events, staff visits, service alerts, and camera health.
- Configurable PostgreSQL connection pooling.
- Transactional event persistence and rollback.
- DLQ handling with original payload and failure metadata.
- Kafka offsets committed only after successful persistence or confirmed DLQ delivery.

## Tests
- 45 integration tests passed; 1 skipped.
- 1 real-Kafka-broker test skipped because KAFKA_TEST_BOOTSTRAP was not configured.
- Python compilation passed.
- git diff --check showed only line-ending warnings.

## Known Limitations
- Durable retry-attempt counting is not implemented.
- Real Kafka broker integration remains unverified.
- Floor-plan primary key is currently named id rather than plan_id.
- Camera calibration uses calibration_ref and calibration_version; confirm mapping to calibration_path with the CV team.

Transient database failures leave the Kafka offset uncommitted for redelivery.

## Test Command
python -m pytest tests/integration -q

## Environment
Tests used a disposable local PostgreSQL database, not production or shared Neon.

## Delivery Status
Database and Kafka persistence implementation is complete for the verified scope. Retry-attempt tracking and real-broker verification remain follow-up items.
