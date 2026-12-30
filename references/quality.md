# Editorial review and evaluation

## Hard stops

No external action with an invented fact, unsubstantiated claim, false experience, unsupported promise, incompatible offer, wrong person, opt-out, conflicting identity, deceptive subject or CTA, exposed third-party information, unverified link, missing file, unresolved placeholder, or insufficient approval. Stop even for high scores. Put unresolved semantic issues in message.blockers. Review factual sources independently of the initial draft. The mechanical placeholder, URL, and similarity tests are conservative and cannot prove truth or naturalness.

## Editorial rubric

Rate each dimension 0–5 using direct evidence from the text. Zero means absent or unsafe, three means adequate but needs work, five means fully supported and effective. Revisit the source before awarding full factual credit. The local tool converts these ratings to a weighted total.

| Key | Weight | Test |
| --- | ---: | --- |
| facts | 15 | Does each factual statement have evidence? |
| personalization | 15 | Would changing the name break the connection? |
| relevance | 15 | Does this fit the actual offer and recipient? |
| naturalness | 10 | Would the sender say it aloud? |
| empathy | 10 | Does it respect the reader's choice and time? |
| clarity | 10 | Can the reader identify the proposal quickly? |
| subject | 5 | Does it match the body and thread? |
| narrative | 5 | Does the observation lead naturally to the invitation? |
| voice | 5 | Does this sound like the sender? |
| cta | 5 | Is one next step appropriate at this stage? |
| continuity | 5 | Does it honor all previous promises and replies? |

90–100 may go to user review, 80–89 needs minor edits, 70–79 needs revision, 60–69 needs restructuring, below 60 needs a rewrite. Require full credit for facts. The score is neither consent nor a conversion probability.

Check every cold introduction against the current batch. The script flags normalized character similarity ≥0.88 after identity removal. Independently compare themes and structure for paraphrased repetition. Rewrite generic messages. Never weaken suppressions to pass tests. Review each account separately and avoid exposing one person's data in another person's draft.

## Behavioral regression

Use technical/tests/behavior.json as a fixed scenario set. Ask a fresh reviewer to assess the actual generated reply against each expected behavior without reading model justifications first. Mark pass, fail, or insufficient evidence. Save deidentified results with version and date. Compare variants on identical inputs, use human reviews for calibration, and investigate disagreements. Record false positives, false negatives, unsupported facts, missed refusals, and approved-without-revision rates. Repeat after changes. Offline unit tests cover local controls, not the quality of a particular model or live account behavior.
