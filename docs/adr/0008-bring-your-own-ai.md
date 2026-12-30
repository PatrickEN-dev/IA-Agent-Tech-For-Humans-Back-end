# 0008. The customer's own assistant may ask, and only the customer approves

**Status:** accepted, 2026-12-30. Off by default (`MCP_ENABLED`).

## Context

People already use an AI assistant they chose themselves. They will want it to look at their credit
and prepare a request. The rule of this project does not change because the model belongs to somebody
else: the model reads and asks, code decides, the customer confirms.

## Decision

The API can also serve MCP over Streamable HTTP, at `/mcp`, in the same process.

- Five tools read (summary, simulation, decisions, explanation, status). They call the same services
  as the chat.
- One tool, `propose_limit_increase`, puts a request in the customer's chat. It writes no decision.
  The customer confirms or refuses it there, with the same card as any other request, and the decision
  keeps the origin `external_agent`.
- No tool confirms, and there is no tool to ask for that. There is also no free text field from the
  assistant to the customer, because it would arrive in the voice of the bank.
- A "yes" typed in the chat does not approve a request from outside until the chat has asked about it.
  The request arrives without the customer looking, so the "yes" may be meant for something else.
- The access belongs to one signed-in conversation and ends with it. The customer sets the highest
  limit a request may ask for, sees the last calls, and can revoke it. Revoking also withdraws the
  request that was waiting.
- Limits: 30 calls per minute for each token, and 5 requests per day for each customer.

## This is demo authentication, not OAuth

The token is a random string in a header. It is shown once and stored as a hash. A real bank would use
OAuth with the customer's consent on the bank's own page, and clients that only support OAuth cannot
connect to this server.

## Rejected

- **A tool that confirms, protected by a prompt.** A prompt is a request, not a control.
- **Asking for the confirmation through MCP (elicitation).** The question would be shown by the
  assistant, so the assistant could answer it.
- **A separate service.** The proposal lives in the memory of the chat session, and the free plan has
  one process.

## Cost

The package is imported only when the feature is on. Measured on Windows 11 with Python 3.12, median
of three boots, before any traffic:

| | Private memory | Working set |
|---|---|---|
| `MCP_ENABLED=false` | 87 MB | 105 MB |
| `MCP_ENABLED=true` | 114 MB | 132 MB |

So it costs about 27 MB. This was not measured on the Linux image that runs in production.

## Evidence

In [`tests/test_mcp_server.py`](../../tests/test_mcp_server.py), with the official SDK client on both
protocol revisions (2025-11-25 and 2026-07-28):

- `test_no_tool_can_or_seems_to_approve`
- `test_a_proposal_waits_for_the_customer_and_runs_once`
- `test_a_yes_meant_for_something_else_does_not_approve`
- `test_hostile_arguments_never_move_the_limit`
- `test_a_token_never_reaches_another_customer`
- `test_revoking_beats_a_call_that_was_waiting`

In [`tests/test_agent_access.py`](../../tests/test_agent_access.py):

- `test_the_token_is_shown_once_and_stored_as_a_hash`
- `test_the_access_ends_with_the_conversation`
- `test_switched_off_is_the_default_and_the_package_is_not_imported`

## Known limits

- The two quotas live in memory, like the sessions. A restart clears them.
- The server answers a browser page only if its origin is listed in `CORS_ORIGINS`.
- Only the SDK client was used so far. No desktop assistant was tried yet.
