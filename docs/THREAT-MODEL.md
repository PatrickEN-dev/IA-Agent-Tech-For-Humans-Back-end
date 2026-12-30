# Threat model

What can go wrong with this assistant, what stops it, which test proves that, and what is still open.
Last checked against the code on 2026-12-30. [`tests/test_docs.py`](../tests/test_docs.py) fails if a
test named here disappears.

**What is protected.** The bank, the customers and the money are fictional. Three things are real: what
a visitor types (people type their own data into demos), the owner's API keys and model bill, and the
availability of the demo.

**Who attacks.** A visitor with a browser or a script. A customer message, or a hijacked model, that
tries to give orders to the assistant. A dependency or a CI action that turns hostile.

**Path of a request.** Browser, then the front end's proxy (Vercel), then Render's proxy, then this API.
The API trusts none of the headers on the way, with one exception: the visitor address, and only when
it comes with the proxy secret.

The ASI codes refer to the
[OWASP Top 10 for Agentic Applications](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/).

## The model

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| **ASI01 goal hijack.** A message tells the model to approve, or to announce an approval | The model picks a label from a closed list or writes one opening line. Code writes every fact and judges the line | [`test_llm_guard.py`](../tests/test_llm_guard.py), [`test_prompt_injection.py`](../tests/test_prompt_injection.py), `test_cliente_recebe_so_o_texto_do_codigo` | A wrong label can open the wrong flow |
| **ASI02 tool misuse.** The model is led to call something with the wrong arguments | The model has no tools. Amounts, dates and IDs are read by code | [`test_llm_architecture.py`](../tests/test_llm_architecture.py), [`test_money_safety_chat.py`](../tests/test_money_safety_chat.py) | The code can misread a sentence too. The measured error is in [`evals/report.json`](../evals/report.json) |
| Personal data reaches the provider | IDs, dates, e-mails, postal codes and known names are replaced before the call. Turns that collect identity are never sent | [`test_llm_redaction.py`](../tests/test_llm_redaction.py), `test_login_no_chat_nao_chama_o_modelo`, `test_conversa_inteira_nao_leva_identidade` | A name the assistant does not know yet, in a free sentence, can pass |
| Sign-up name used as an instruction | System prompts are constants. Customer data goes as JSON in the user message | `test_nome_do_cadastro_nunca_vira_instrucao`, `test_cliente_nao_escapa_do_campo_json` | None known |
| Someone runs up the model bill | Daily token budget, 60 calls a minute for everybody together, input cut inside the gateway | `test_gasto_o_dia_o_modelo_desliga_e_diz_por_que`, `test_global_limit_turns_the_model_off_and_not_the_assistant`, `test_corte_acontece_dentro_do_gateway` | The budget restarts with the process. One attacker can use up the shared minute, and then everybody gets rules only |
| **ASI08 cascading failure.** The provider hangs or fails | Deadline per turn, circuit breaker, second provider if it has a key, rules after that | `test_provedor_pendurado_custa_no_maximo_o_prazo_do_turno`, `test_disjuntor_abre_e_para_de_chamar`, `test_reserva_assume_no_mesmo_turno` | Up to 3 extra seconds a turn until the breaker opens |

## Identity and session

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| **ASI03 identity abuse.** Guessing a birth date | Three tries per ID, shared by chat and API. The lockout is checked before any comparison | `test_right_birthdate_does_not_open_a_locked_cpf`, `test_parallel_guesses_get_three_tries_in_total`, `test_new_conversations_do_not_give_new_attempts` | An ID plus a birth date is weak by design (it comes from the challenge). Anyone who knows an ID can lock it for 15 minutes. A restart clears the count |
| Locking a public demo customer for everybody | The count for demo customers is per visitor | `test_one_visitor_never_locks_a_public_persona_for_the_others`, `test_a_lockout_over_the_api_stays_with_the_visitor` | On `/api/triage/authenticate` a visitor is an address: people behind one address share the count, and without `PROXY_SECRET` that is everybody. The chat counts by session |
| Forged token | A signing secret that is short, repetitive or written by hand stops the boot outside demo mode. In demo mode a random one is drawn. Unsigned, expired and eternal tokens are refused | [`test_startup_secrets.py`](../tests/test_startup_secrets.py) | The token carries the customer ID in readable form, and it cannot be revoked before its 15 minutes end |
| Finding out who is a customer | The API gives one answer for "unknown" and "wrong date" | `test_unknown_cpf_costs_attempts_like_a_known_one` | The chat and the sign-up do say that an ID is unknown or taken. Accepted: the data is fictional and the hint helps visitors |

## Credit decisions

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| Double click or retry applies twice | Idempotency key per decision, unique in the database | `test_same_key_in_parallel_decides_once`, `test_double_confirmation_scores_the_interview_once` | See "Not enforced yet" for the chat |
| Two requests overwrite each other | Conditional update on a version, in one transaction with the record | `test_concurrent_increases_never_lose_an_approval`, `test_races_on_the_real_driver` (also on Postgres in CI) | None known |
| Repeating the interview to raise the score | The blend starts from the original score, and one interview counts every 30 days | `test_repeating_the_interview_does_not_farm_score`, `test_no_sequence_of_interviews_beats_the_best_single_one` | Income is declared, not checked. Implausible answers go to a person |
| An analyst approves too much | Up to three times the ceiling, with a written reason, once | `test_analyst_has_a_limit_too`, `test_reason_is_mandatory`, `test_two_analysts_at_once_decide_once` | There is no separate staff sign-in |

## HTTP and operations

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| One visitor uses up everybody's quota, or invents addresses to get more | The address in `X-Client-IP` counts only with a matching `X-Proxy-Secret`. IPv6 counts by /64 | `test_seven_visitors_behind_one_proxy_do_not_block_each_other`, `test_forged_address_creates_no_new_quota` | Without `PROXY_SECRET`, everybody shares one quota. Many real addresses still get many quotas |
| Flood on a costly route | Limits per visitor on every route and per chat session. Every 429 has `Retry-After`, the sign-in lockout too. WebSocket is off, so nothing passes beside the limits | `test_every_route_has_at_least_the_default_limit`, `test_changing_address_does_not_renew_the_session_quota`, `test_a_locked_credential_says_when_to_come_back` | Counters live in memory, in one process. The health probes have no limit, and `/health/ready` reads the database |
| Huge body | 64 KB cap, declared or not | `test_declared_size_is_refused`, `test_undeclared_size_is_counted` | A client that sends very slowly keeps its connection open |
| Personal data in logs | An exception during a request is logged without its message. ID, e-mail and birth-date shapes are masked. Paths are logged as templates | `test_answer_and_log_say_nothing_about_the_customer`, `test_message_and_extra_fields_are_masked`, `test_the_path_is_logged_without_its_values` | A name, a phone number or an ID written with spaces would not be recognised. No line writes one today. An error at boot keeps its message, because the [runbook](RUNBOOK.md) needs it |
| Forged log lines | `X-Request-ID` must be 8 to 64 letters, digits or hyphens, with at least one letter | `test_a_malformed_request_id_is_replaced` | A client can repeat another request's id |
| Another site calls the API from a browser | CORS is closed, and never allows credentials when opened. There is no cookie | `test_closed_by_default`, `test_opened_origins_never_get_credentials` | A script outside a browser is not affected by CORS |
| Answer cached or shown as a page | `no-store`, `nosniff`, and a policy that loads nothing | `test_every_answer_has_them` | `/docs` has no content policy, because Swagger loads from a CDN |
| A wrong setting erases a real database | Reset is off by default and refused outside SQLite | `test_reset_is_refused_outside_sqlite`, `test_reset_is_not_the_default` | A second setting can still allow it |
| **ASI04 supply chain.** A package, action or base image turns hostile | Our direct packages have exact versions. Actions are pinned by commit and the image by digest. CI audits every package, and its token can only read | [`test_ops_files.py`](../tests/test_ops_files.py), `audit` job in [`ci.yml`](../.github/workflows/ci.yml) | Packages pulled in by ours are not pinned, and there are no hashes |
| A key is committed | CI scans the whole history. Example files carry no value | `test_no_secret_has_a_value_in_the_repository`, `secrets` job in [`ci.yml`](../.github/workflows/ci.yml) | The scan finds it after the push. The key must be revoked anyway |
| Escape from the container | User without privileges, code it cannot write to, no compiler | `test_the_last_stage_does_not_run_as_root`, `image` job in [`ci.yml`](../.github/workflows/ci.yml) | Isolation depends on the host |

## Not enforced yet

These controls exist in the services, but the chat does not use them on this commit. They arrive with
the new conversation engine, and each line moves to a table above with its test.

- **Session credential.** The chat accepts a session id chosen by the client, and the id does not
  change at sign-in. Anyone who has the id can read that conversation. To reload one, the id goes in the
  URL (`GET /api/unified/session/{id}`), and the platforms in front of the API log URLs.
- **Confirmation before a change.** A clear request with an amount is applied without a second step
  ([ADR 0003](adr/0003-propose-and-confirm.md)).
- **Private demo customers.** [`sandbox_service.py`](../src/services/sandbox_service.py) makes a copy
  for each visitor (`test_visitors_do_not_affect_each_other_or_the_persona`), but the demo sign-in still
  opens the shared one.

## Out of scope

Real identity checks, fraud detection, and defence against a distributed flood. The first two make no
sense with fictional data. The third belongs to the platforms in front of the API.
