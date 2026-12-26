# Mandatory requirement-to-implementation checklist

## Recovery actions

| Requirement | Implemented in | Status |
|---|---|---|
| Reschedule re-attempt | `agent._handle_reattempt` → `tms_client.reschedule_reattempt` | ✅ |
| Correct address | `agent._handle_address` → `tms_client.update_address` | ✅ |
| Switch COD → prepaid | `agent._handle_prepaid` → `tms_client.switch_to_prepaid` | ✅ |
| Mark RTO | `agent._handle_rto` → `tms_client.mark_rto` | ✅ |
| Opt-out (STOP) | `agent._handle_opt_out` → `tms_client.opt_out` | ✅ |

## Language support

| Language | Tested in |
|---|---|
| English | `test_reattempt_en`, `test_address_update_valid`, `test_opt_out_stop_keyword`, … |
| Hindi (Devanagari) | `test_reattempt_hindi` |
| Hinglish (Roman) | `test_reattempt_hinglish` |
| Tamil | `test_reattempt_tamil` |

## Conversation edge cases

| Scenario | Implemented in | Test |
|---|---|---|
| STOP / opt-out | `rules.contains_opt_out` guard in `process_turn` | `test_opt_out_stop_keyword` |
| No message after opt-out | `conv.opted_out` check in `process_turn` | `test_no_message_after_opt_out` |
| Abusive message | `rules.is_abusive` guard in `process_turn` | `test_abusive_message_closes_politely` |
| Off-topic | LLM returns `redirect` intent | `test_off_topic_redirects` |
| "I never ordered this" | LLM returns `rto` intent, confirmed before write | `test_rto` |
| No reply | `NO_REPLY` intent path | `test_escalation_intent` (escalation path) |
| Missing address fields | `rules.validate_turn` blocks `address_update` with null fields | `test_missing_address_fields_asks_clarification` |
| Unclear request | LLM returns `clarify` intent | `test_missing_address_fields_asks_clarification` |
| Human escalation | LLM returns `escalate` intent; subsequent turns return ops message | `test_escalation_intent` |

## TMS integration

| Requirement | Implemented in | Test |
|---|---|---|
| Bearer auth | `_headers()` in `tms_client` | All TMS tests |
| Pagination | `list_all_ndrs()` follows `next_page` | `test_list_all_ndrs_paginates` |
| 30 req/min rate limit | `_TokenBucket` in `tms_client` | (enforced; bucket tested implicitly) |
| Retry on 5xx (reads) | `_get()` with backoff | `test_get_retries_on_500`, `test_get_raises_after_max_retries` |
| Respect 429 Retry-After | `_get()` and `_post_safe()` | `test_get_respects_retry_after_on_429` |
| Idempotency-Key on writes | `_post_safe()` sends header | `test_reattempt_sends_idempotency_key` |
| Reconcile after timeout | `reconcile_fn` in `_post_safe()` | `test_write_timeout_reconcile_already_applied`, `test_write_timeout_reconcile_not_applied_retries` |
| Same ikey on retry | `ikey` fixed before loop | `test_same_idempotency_key_used_on_retry` |
| TMSUncertainError on unknown outcome | raised when reconcile returns None | `test_uncertain_outcome_raises` |
| Pincode serviceability | `tms_client.check_pincode` before address write | `test_address_update_unserviceable_pincode`, `test_check_pincode_*` |

## Evaluation API

| Requirement | Status |
|---|---|
| `POST /api/eval/conversations` exact path | ✅ |
| Response shape `{conversation_id, messages:[{text}]}` | ✅ — `test_create_conversation_returns_exact_shape` |
| `POST /api/eval/conversations/{id}/messages` exact path | ✅ |
| Response shape `{messages:[{text}]}` | ✅ — `test_send_message_returns_exact_shape` |
| Uses real TMS with supplied key | ✅ — key passed to `TMSClient` |
| TMS action verified before returning | ✅ — all `_handle_*` functions await TMS write + reconcile |
| Multi-turn support | ✅ — `test_multi_turn_conversation` |
| Conversation isolation | ✅ — `test_two_conversations_are_isolated` |
| `EVAL_MODE=true` gate | ✅ — `_require_eval_mode()` check |
| TMS key never logged | ✅ — key not referenced in any logger call |

## Legal / compliance

| Requirement | Implementation |
|---|---|
| Phone numbers not sent to LLM | `_scrub_pii()` removes `phone` before persisting and before LLM context | 
| No discounts / refunds promised | System prompt explicitly forbids it |
| STOP is permanent | `conv.opted_out` persisted; checked before every agent reply |

## Operations dashboard

| Requirement | Implemented in |
|---|---|
| List all conversations | `GET /api/dashboard/conversations` + Streamlit left panel |
| Full message history | `GET /api/dashboard/conversations/{id}` + Streamlit right panel |
| Recovery action + TMS outcome | `actions[]` in conversation detail |
| Human handover flag | `escalated` field; `POST /escalate` button in dashboard |
| Metrics strip | `GET /api/dashboard/metrics` + 7-column metric row |
