# Database Migrations

## Duplicate Migration Numbers

The following migration numbers have two files each. Do **not** rename them (existing databases already record the original filenames). Each pair touches independent tables and must be applied in lexicographical order:

- **023**
  1. `023_create_hybrid_rag_schema.sql`
  2. `023_enhance_payments_and_refunds_schema.sql`
- **027**
  1. `027_create_queue_tables.sql`
  2. `027_create_soap_notes.sql`
- **037**
  1. `037_ag10_diagnostic_preparation_evidence.sql`
  2. `037_ag11_followup_agent_schema.sql`
- **042**
  1. `042_notifications_delivery_and_phone_indexes.sql`
  2. `042_service_billing.sql`
