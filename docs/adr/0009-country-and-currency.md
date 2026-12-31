# 0009. The account has a country, and the screen has a language

**Status:** accepted, 2026-12-30.

## Context

The assistant always spoke Portuguese and English, but it only knew one country. An American who opened the
English page was asked for a CPF, saw a limit in `R$` and had to say how many dependents they have. Translating the
words did not make it a product for them.

## Decision

**Country and language are two things.** A Brazilian who lives in Boston can read an American account in Portuguese.
The language belongs to the screen. The country belongs to the account, in the column `clients.country`.

- **A request without a country is Brazilian.** The API never guesses it from the language, the address or the
  browser. The front end that was already on the air sends none, and gets the same answers as before, plus the new
  fields.
- **The policy comes from the customer's row**, never from the request. Each decision keeps the version that made it
  (`2027.1` or `US-2027.1`), so an old one is explained with its own table.
- **One engine, two tables.** What differs is a row in [`table.py`](../../src/country/table.py) or a text in
  `src/i18n/messages/us`. The code asks the row for what it needs ("which postal question?") and does not compare
  country codes.
- **Amounts are never converted.** A limit in dollars is its own number. `R$ 5,000` typed in an American account is
  asked again.

### What an American account has

| | Brazil | United States |
|---|---|---|
| Signs in with | CPF | Customer ID, like `AG-4827-1936`, that only exists in this bank |
| Date of birth | Day first | Month first when the question is in English |
| Interview | Income, work, expenses, dependents, open debts | Income, work, expenses, debt past due |
| Address at sign-up | CEP, optional | State, optional |
| A refusal by the system | The rule, and what would change it | The same, after up to four main reasons |

**A Customer ID, and not a Social Security number.** A public demo must not invite a real one. The ID has eight
digits because a Social Security number has nine, so one can never be the other. If somebody types one anyway, it is
refused and not kept.

**No question about dependents.** A lender in the United States may ask it, if it asks everybody. Our Brazilian
table gives up to 100 points for having no children, and nothing in this demo needs that for an American.

**The reasons of a refusal are the factors that lost the most points.** They come from the same function that
calculates the score, so they are the real ones. "Your score is low" is never one of them.

## Inspired by the rules, not compliant with them

The interview and the reasons follow ideas of American credit rules: Regulation B, on
[what may be asked](https://www.law.cornell.edu/cfr/text/12/1002.5) and on
[how to explain a refusal](https://www.law.cornell.edu/cfr/text/12/1002.9). No lawyer checked this. The product does
not claim to comply with any law, sends no legal notice and consults no credit bureau. The score is the bank's own,
from 0 to 1,000, and is not a FICO score.

## Rejected

- **Deciding the country by the language.** The front end on the air sends only the language, and the English
  evaluation runs with Brazilian customers. Both would have changed.
- **The Social Security number, or its last four digits.** Four digits prove little, and both ask for a piece of a
  real document.
- **Converting the limits.** A limit is a decision of the bank, and it cannot move with the exchange rate.
- **A copy of the code for each country.** Every correction would have to be made twice.
- **Renaming the column `cpf`.** It holds the key of the account in both countries. Five other columns point to it,
  and no customer gains anything from the change.

## Evidence

- `test_a_client_that_sends_no_country_is_in_brazil` and `test_entering_as_a_customer_brings_the_country_of_the_account`,
  in [`tests/test_country_session.py`](../../tests/test_country_session.py)
- `test_the_policy_comes_from_the_customer` and `test_no_american_reads_a_brazilian_word`, in
  [`tests/test_country.py`](../../tests/test_country.py)
- `test_a_brazilian_and_an_american_do_not_mix_in_the_same_process` and
  `test_an_american_refusal_carries_its_reasons_in_every_channel`, in
  [`tests/test_us_contract.py`](../../tests/test_us_contract.py)
- The report of the [Brazilian evaluation](../../evals/report_conversations.json) did not change. The
  [American one](../../evals/report_us.json) is another file.

## Known limits

- The American set of the evaluation is small, and the author of the engine wrote it.
- An American account can only be created in the chat. `POST /api/signup` creates Brazilian ones.
- Eastern time is used for everybody in the United States.
- State laws, joint applicants and the special rules for people under 21 are not treated.
