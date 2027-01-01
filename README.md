# Three-way payment reconciliation

A prototype that connects three records of the same money: the remittance a health insurer sends, the deposit on the bank statement, and the monthly invoice of an outsourced billing service.

It was built for the Digital Transformation course at WSB University. The case, Northline Medical Supply, is a pseudonym. All data in this repository is synthetic.

## How it works

1. X12 835 remittance files and a bank export are read into one schema.
2. Records with the same trace number and total are matched. So are records where payer and amount fit only one pair within three days.
3. Bulk deposits, split payments and damaged trace numbers become suggestions with a confidence score. A person confirms or rejects each one.
4. Everything else goes to an exception queue with a reason. Remittances that pay nothing are listed separately.
5. Claim adjustments are sorted into follow-up categories by a rule table, or by a language model if one is configured.
6. The invoice charges the fee only on accepted matches and shows how the total ties to the bank statement.

## Run it

Python 3.11 or newer is required.

```
pip install -e .
reconcile import data/synthetic/2026-11 work/2026-11.db --period 2026-11 --fee-rate 6
reconcile serve work/2026-11.db
```

Then open http://127.0.0.1:5000. Tests run with `python -m unittest discover tests`.

## Models

| File in `models/` | Shows |
|---|---|
| `as_is.bpmn` | Month-end process before the change, with the waste marked |
| `to_be.bpmn` | The same process with the prototype |
| `use_cases.svg` | Who uses the system and for what |
| `uc01_sequence.svg` | Messages during UC01, reconcile monthly collections |
| `components.svg` | Parts of the prototype; arrows point to what a part uses |

Each has a PNG copy. The `.bpmn` files open in any BPMN 2.0 editor, for example [bpmn.io](https://demo.bpmn.io).

## Evaluation

```
reconcile evaluate-matching --seeds 201-230
reconcile evaluate-classifier --split test
```

Seeds 1 to 10 were used while writing the rules. Seeds 101 to 130 were used for a first evaluation, after which the rules were corrected. Seeds 201 to 230 are the final evaluation. Results are in `results/`.

To test a prompt, set `LLM_API_URL`, `LLM_API_KEY` and `LLM_MODEL` for a service that follows the chat completions format, then add `--prompt prompts/v1.md` or `--prompt prompts/v2.md`. On a free plan use synthetic cases only, because the provider may keep what it receives.

## Limits

- The same authors wrote the synthetic data and the matching rules. The results show that the prototype handles the situations it was designed for, not how it performs on real payments.
- The labels in `data/labels` are synthetic cases and have not been reviewed by a second person yet.
- An 835 file carries remark codes but no remark text. The evaluation cases include such text, as shown on payer portals, so classifier scores do not describe what `import` can reach with codes alone.
- `reconcile deidentify` replaces identifiers and shifts dates in real files for local testing. Shifted dates do not meet the HIPAA Safe Harbor standard, so its output must not be published.
