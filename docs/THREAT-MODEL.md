# Threat model

What can go wrong with this assistant, what stops it, which test proves that, and what is still open.
Last checked on 2026-12-30, line by line, by attacking a local copy of both halves.
[`tests/test_docs.py`](../tests/test_docs.py) fails if a test named here disappears. The rows about American accounts
came after that check, and only their tests prove them.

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
| **ASI01 goal hijack.** A message tells the model to approve, or to announce an approval | The model picks a label from a closed list or writes one opening line. Code writes every fact and judges the line | [`test_llm_guard.py`](../tests/test_llm_guard.py), [`test_prompt_injection.py`](../tests/test_prompt_injection.py), `test_cliente_recebe_so_o_texto_do_codigo` | A wrong label can open the wrong flow. A vague courtesy ("you are in now") passes the judge, but only as the first line of a greeting, a thank-you or a menu, above text written by code |
| **ASI02 tool misuse.** The model is led to call something with the wrong arguments | The model has no tools. Amounts, dates and IDs are read by code | [`test_llm_architecture.py`](../tests/test_llm_architecture.py), [`test_money_safety_chat.py`](../tests/test_money_safety_chat.py) | The code can misread a sentence too. The measured error is in [`evals/report.json`](../evals/report.json) |
| Personal data reaches the provider | IDs, dates, e-mails, phone numbers, postal codes and known names are replaced before the call. Turns that collect identity are never sent | [`test_llm_redaction.py`](../tests/test_llm_redaction.py), `test_login_no_chat_nao_chama_o_modelo`, `test_conversa_inteira_nao_leva_identidade` | A name the assistant does not know yet, in a free sentence, can pass. So can an ID spelled out in words |
| **A visitor types a real Social Security number.** An English page that asks for an ID can invite that | The bank asks for its own Customer ID. What has the shape of a Social Security number or an ITIN is refused before the message is kept, read or sent to the model, and the answer never says if it looked valid. The history, the trace, the log and the text for the model have the same filter behind that | `test_a_social_security_number_is_refused_and_costs_no_try`, `test_the_number_reaches_no_history_trace_log_or_model`, `test_at_the_id_question_nine_digits_are_enough`, `test_the_direct_sign_in_refuses_it_and_spends_no_attempt`, `test_the_lab_refuses_a_social_security_number`, and the attacks in [`eval_agent.py`](../scripts/eval_agent.py) | A number spelled out in words, or cut in two messages, is not recognized. In a Brazilian session, nine digits together are an unfinished CPF: they get the usual answer, and only the history and the log hide them |
| Sign-up name used as an instruction | System prompts are constants. Customer data goes as JSON in the user message | `test_nome_do_cadastro_nunca_vira_instrucao`, `test_cliente_nao_escapa_do_campo_json` | None known |
| Someone runs up the model bill | Daily token budget, 60 calls a minute for everybody together, input cut inside the gateway | `test_gasto_o_dia_o_modelo_desliga_e_diz_por_que`, `test_global_limit_turns_the_model_off_and_not_the_assistant`, `test_corte_acontece_dentro_do_gateway` | The budget restarts with the process. One attacker can use up the shared minute, and then everybody gets rules only |
| **ASI08 cascading failure.** The provider hangs or fails | Deadline per turn, circuit breaker, second provider if it has a key, rules after that | `test_provedor_pendurado_custa_no_maximo_o_prazo_do_turno`, `test_disjuntor_abre_e_para_de_chamar`, `test_reserva_assume_no_mesmo_turno` | Up to 4 extra seconds a turn until the breaker opens |

## Identity and session

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| **ASI03 identity abuse.** Guessing a birth date | Three tries per ID, shared by chat and API. The lockout is checked before any comparison | `test_right_birthdate_does_not_open_a_locked_cpf`, `test_parallel_guesses_get_three_tries_in_total`, `test_new_conversations_do_not_give_new_attempts` | An ID plus a birth date is weak by design (it comes from the challenge). Anyone who knows an ID can lock it for 15 minutes. A restart clears the count |
| Locking a public demo customer for everybody | The count for demo customers is per visitor | `test_one_visitor_never_locks_a_public_persona_for_the_others`, `test_a_lockout_over_the_api_stays_with_the_visitor` | On `/api/triage/authenticate` a visitor is an address: people behind one address share the count, and without `PROXY_SECRET` that is everybody. The chat counts by session |
| Someone else's session | The API draws the id, changes it at sign-in, and never takes it from the URL. An unknown id opens nothing | `test_signing_in_by_typing_changes_the_session_id`, `test_the_old_id_dies_when_it_rotates`, `test_unknown_session_is_404`, `test_one_visitor_never_reaches_the_other` | Whoever has the id is the customer until it expires: 30 minutes idle, 2 hours in total |
| One visitor changes the demo customer of another | Each sign-in as a demo customer gets a private copy | `test_visitors_do_not_affect_each_other_or_the_persona`, `test_two_visitors_who_type_the_same_public_cpf` | None known |
| Forged token | A signing secret that is short, repetitive or written by hand stops the boot outside demo mode. In demo mode a random one is drawn. Unsigned, expired and eternal tokens are refused | [`test_startup_secrets.py`](../tests/test_startup_secrets.py) | The token carries the customer ID in readable form, and one from `/api/triage/authenticate` lives its full 15 minutes. The one from the chat ends with the conversation (`test_the_chat_token_ends_with_the_conversation`) |
| One visitor fills the memory and pushes the others out | At most 500 sessions and 500 private copies. When the store is full, the oldest visitor who has not signed in leaves first, and new arrivals keep a fifth of the room, so whoever is about to sign in is not thrown out | `test_memory_is_bounded_and_anonymous_sessions_leave_first`, `test_a_full_store_does_not_push_out_who_has_just_arrived`, `test_live_copies_and_live_sessions_have_the_same_ceiling` | One address may sign in as a demo customer 30 times a minute. In under 20 minutes that ends the oldest signed-in conversations, and they have to start again |
| Finding out who is a customer | The API gives one answer for "unknown" and "wrong date" | `test_unknown_cpf_costs_attempts_like_a_known_one` | The chat and the sign-up do say that an ID is unknown or taken. Accepted: the data is fictional and the hint helps visitors |
| Trying Customer IDs until one opens the private copy of another visitor. There are only 10 million of them, and the birth date of a copy is public | A typed ID never opens an American private copy. The chat, the sign-up and the API answer as if nobody had it | `test_the_id_of_a_private_copy_looks_unknown`, `test_asking_for_an_account_does_not_tell_who_exists`, `test_the_rest_endpoint_answers_the_same_for_a_copy` | An American test account can be found like this, and it has only its birth date and the lockout to protect it. A Brazilian copy can still be found by its CPF, among a billion possible ones |

## Credit decisions

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| Double click or retry applies twice | Idempotency key per decision, unique in the database. The chat sends the id of the confirmed action as the key | `test_same_key_in_parallel_decides_once`, `test_double_confirmation_scores_the_interview_once`, `test_a_repeated_confirmation_changes_nothing_more` | The two routes of the challenge take no key. A repeated `confirm` there can leave a second record, and changes nothing more |
| A sentence that only looks like a request moves the limit | On every route, a limit or a score moves only after a yes. In the chat the yes answers a proposal, which expires after 10 minutes and dies if the limit moved. The two routes the challenge asks for, `/api/credit/request_increase` and `/api/interview/submit`, say what would happen and write nothing until the body has `confirm: true` | `test_nothing_is_written_before_the_yes`, `test_no_token_route_writes_without_a_confirmation`, `test_no_session_route_moves_the_credit_by_itself`, `test_button_confirms_once_even_when_clicked_five_times`, `test_expired_action_writes_nothing_and_is_offered_again`, and the attacks in [`eval_agent.py`](../scripts/eval_agent.py) | The rules may misread who or what a sentence is about. The card shows both values before the yes. On the two routes the program that calls them decides what the customer sees, and only `seen_limit`, which is optional, ties the yes to the limit that was shown |
| Two requests overwrite each other | Conditional update on a version, in one transaction with the record | `test_concurrent_increases_never_lose_an_approval`, `test_races_on_the_real_driver` (also on Postgres in CI) | None known |
| Repeating the interview to raise the score | The blend starts from the original score, and one interview counts every 30 days | `test_repeating_the_interview_does_not_farm_score`, `test_no_sequence_of_interviews_beats_the_best_single_one` | Income is declared, not checked. Implausible answers go to a person |
| An account is decided with the rules or the currency of the other country | The policy comes from the customer's row, never from the request, the screen or the language. Each decision keeps the version that made it. A page that sends no country, and so would write `R$` before dollars, cannot open an American account | `test_the_policy_comes_from_the_customer`, `test_an_american_account_is_decided_by_the_american_policy`, `test_a_brazilian_and_an_american_do_not_mix_in_the_same_process`, `test_a_client_that_never_sent_a_country_cannot_pick_an_american` | The American rules are inspired by the law and were not checked by a lawyer |
| An analyst approves too much | Up to three times the ceiling, with a written reason, once | `test_analyst_has_a_limit_too`, `test_reason_is_mandatory`, `test_two_analysts_at_once_decide_once` | There is no separate staff sign-in |

## The customer's own assistant (MCP)

Off unless `MCP_ENABLED` is true ([ADR 0008](adr/0008-bring-your-own-ai.md)).

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| **ASI02 tool misuse.** A hostile assistant raises the limit | It can read and propose. No tool confirms, and the customer decides on the card in the chat | `test_no_tool_can_or_seems_to_approve`, `test_a_yes_meant_for_something_else_does_not_approve`, `test_hostile_arguments_never_move_the_limit` | A customer who confirms without reading |
| The token leaks | It belongs to one conversation, is stored as a hash, is never read from the URL, and can be revoked | `test_the_token_is_shown_once_and_stored_as_a_hash`, `test_the_access_ends_with_the_conversation`, `test_a_token_in_the_address_is_not_read`, `test_revoking_withdraws_the_open_request` | Until then, whoever has it reads the credit summary. This is demo authentication, not OAuth |
| Customer data reaches the assistant's provider | Answers carry amounts and rules, never what identifies the customer | `test_nothing_that_identifies_the_customer_leaves` | The assistant sees score and limits, which is what the customer asked for |
| The assistant reads dollars as reais, or the opposite | The server names no currency by itself, and every answer carries `currency` | `test_the_assistant_of_an_american_never_hears_about_reais`, `test_no_text_of_the_server_names_a_currency` | What the assistant then tells the customer is not ours to check. The card in the chat shows the currency |
| It insists until the customer gives in | 30 calls a minute per token, 5 requests a day per customer, and a maximum the customer sets | `test_calls_per_minute_are_limited_per_token`, `test_proposals_per_day_follow_the_customer_not_the_token`, `test_a_proposal_above_the_maximum_is_refused` | The counts restart with the process, and the count of the day with a new demo copy. A refusal over the limit is a tool error with the seconds to wait, not a 429 |

## HTTP and operations

| Threat | Control | Test | Remaining risk |
|---|---|---|---|
| One visitor uses up everybody's quota, or invents addresses to get more | The address in `X-Client-IP` counts only with a matching `X-Proxy-Secret`. IPv6 counts by /64 | `test_seven_visitors_behind_one_proxy_do_not_block_each_other`, `test_forged_address_creates_no_new_quota` | Without `PROXY_SECRET`, everybody shares one quota. Many real addresses still get many quotas |
| Flood on a costly route | Limits per visitor on every route and per chat session. Every 429 has `Retry-After`, the sign-in lockout too. WebSocket is off, so nothing passes beside the limits | `test_every_route_has_at_least_the_default_limit`, `test_changing_address_does_not_renew_the_session_quota`, `test_a_locked_credential_says_when_to_come_back` | Counters live in memory, in one process. The health probes have no limit, and `/health/ready` reads the database |
| Huge body | 64 KB cap, declared or not | `test_declared_size_is_refused`, `test_undeclared_size_is_counted` | A client that sends very slowly keeps its connection open. With 300 of them open on each side, the others were still answered in under a second |
| Personal data in logs | An exception during a request is logged without its message. ID, e-mail and birth-date shapes are masked. Paths are logged as templates | `test_answer_and_log_say_nothing_about_the_customer`, `test_message_and_extra_fields_are_masked`, `test_the_path_is_logged_without_its_values`, `test_what_the_assistant_writes_does_not_reach_the_log` | A name, a phone number or an ID written with spaces would not be recognized. No line writes one today: the MCP library did, with the text an assistant sent, and it is now silenced below warnings. An error at boot keeps its message, because the [runbook](RUNBOOK.md) needs it |
| Forged log lines | `X-Request-ID` must be 8 to 64 letters, digits or hyphens, with at least one letter | `test_a_malformed_request_id_is_replaced` | A client can repeat another request's id |
| Another site calls the API from a browser | CORS is closed, and never allows credentials when opened. The API has no cookie, and the only one of the site is the language | `test_closed_by_default`, `test_opened_origins_never_get_credentials` | A script outside a browser is not affected by CORS |
| A redirect sends the token somewhere else | A path with a slash too many is a 404. The framework used to answer it with a redirect built from the `Host` header, over plain HTTP | `test_a_slash_at_the_end_is_not_a_redirect` | None known |
| The database is busy | SQLite writers queue for up to 20 seconds instead of failing at 5, and each write is short | `test_a_writer_waits_for_its_turn_longer_than_the_sqlite_default` | One writer at a time: under a real crowd the answers get slower before they fail |
| Answer cached or shown as a page | `no-store`, `nosniff`, and a policy that loads nothing | `test_every_answer_has_them` | `/docs` has no content policy, because Swagger loads from a CDN |
| A wrong setting erases a real database | Reset is off by default and refused outside SQLite | `test_reset_is_refused_outside_sqlite`, `test_reset_is_not_the_default` | A second setting can still allow it |
| **ASI04 supply chain.** A package, action or base image turns hostile | Our direct packages have exact versions. Actions are pinned by commit and the image by digest. CI audits every package, and its token can only read | [`test_ops_files.py`](../tests/test_ops_files.py), `audit` job in [`ci.yml`](../.github/workflows/ci.yml) | Packages pulled in by ours are not pinned, and there are no hashes |
| A key is committed | CI scans the whole history. Example files carry no value | `test_no_secret_has_a_value_in_the_repository`, `secrets` job in [`ci.yml`](../.github/workflows/ci.yml) | The scan finds it after the push. The key must be revoked anyway |
| Escape from the container | User without privileges, code it cannot write to, no compiler | `test_the_last_stage_does_not_run_as_root`, `image` job in [`ci.yml`](../.github/workflows/ci.yml) | Isolation depends on the host |

## The pages

They live in the front-end repository, with their own tests. What a visitor, an analyst or an assistant
writes is shown as text, never as HTML, and the linter refuses the React property that would change
that. The pages cannot be framed, load scripts only from their own origin, and carry no customer data,
so they can be cached. What remains: the content policy allows inline scripts, because the pages are
built ahead of time, so it would not stop a script that found another way in. The proxy believes the
visitor address that Vercel writes. On another host, that header would come from the visitor.

## Out of scope

Real identity checks, fraud detection, and defense against a distributed flood. The first two make no
sense with fictional data. The third belongs to the platforms in front of the API. Legal compliance is out too, in
both countries: the texts name no law, and nothing here is legal advice.
