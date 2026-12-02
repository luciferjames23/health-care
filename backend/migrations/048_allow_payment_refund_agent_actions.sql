-- 048: Allow the payment/refund service's audit actions in agent_action_logs.
--
-- services/payment_refund_service.py records 'PROCESS_MOCK_PAYMENT' and 'PROCESS_MOCK_REFUND'
-- in agent_action_logs inside the same transaction as the payment/refund. Those names were
-- missing from agent_action_logs_action_name_check (last defined in 027), so the insert
-- failed and rolled back every refund requested from WhatsApp (reschedule / cancellation).
--
-- Backward compatible: the allowed set is only widened. Idempotent: safe to re-run.

ALTER TABLE agent_action_logs DROP CONSTRAINT IF EXISTS agent_action_logs_action_name_check;

ALTER TABLE agent_action_logs
    ADD CONSTRAINT agent_action_logs_action_name_check
    CHECK (action_name IN (
        'SEARCH_HOSPITAL_KNOWLEDGE', 'GET_DOCTOR_AVAILABILITY', 'GET_AVAILABLE_SLOTS',
        'BOOK_APPOINTMENT', 'GET_APPOINTMENT_STATUS', 'CANCEL_APPOINTMENT',
        'RESCHEDULE_APPOINTMENT', 'GET_PATIENT', 'GET_PRE_ADMISSION_STATUS',
        'CREATE_ESCALATION',
        'QUEUE_CHECK_IN', 'QUEUE_SEND_TOKEN_NOTIFICATION', 'QUEUE_SEND_POSITION_UPDATE',
        'QUEUE_SEND_YOU_ARE_NEXT', 'QUEUE_SEND_PROCEED_TO_ROOM',
        'QUEUE_SEND_CONSULTATION_STARTED', 'QUEUE_SEND_PAUSED_NOTIFICATION',
        'QUEUE_SEND_CANCELLED_NOTIFICATION',
        'PROCESS_MOCK_PAYMENT', 'PROCESS_MOCK_REFUND'
    )) NOT VALID;
