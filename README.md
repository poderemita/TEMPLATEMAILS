<p align="center">
  <img src="assets/TEMPLATEMAILS.png" alt="TEMPLATEMAILS" width="540">
</p>

# TEMPLATEMAILS

**An OpenAI Codex skill for writing personalized outreach and planning follow-ups based on how people respond.** Use it on its own or with [ICPFINDER](https://github.com/poderemita/ICPFINDER) to turn verified research into an email you can review before sending.

A useful first email gives the reader a reason to care. TEMPLATEMAILS picks a relevant detail, explains how it connects to your offer, and suggests one concrete next step. When someone replies, asks to reconnect later, or opts out, the plan changes accordingly.

## Who it's for

| Team | Example use |
| --- | --- |
| Marketing and growth | Compare subject lines and test one messaging idea at a time. |
| Sales, SDRs, and BDRs | Draft first-touch emails, handle objections, and time follow-ups. |
| Partnerships and creator relations | Connect a collaboration idea to a specific project or community. |
| Agencies and consultants | Maintain a distinct voice and approval history for each client. |
| Customer success | Prepare meeting recaps, deliverables, onboarding notes, and kickoff emails. |
| Founders | Test a value proposition with a small group of potential customers. |

## Get started

Clone the skill into your Codex skills directory and open a new conversation in your project.

```sh
git clone https://github.com/poderemita/TEMPLATEMAILS.git "$HOME/.codex/skills/templatemails"
```

For a single draft, try this fictional example.

> Use $templatemails to draft an email to a workshop organizer whose participants sketch local plants. I design printable field guides. Offer a sample sketch, explain your choice of opening, and suggest two follow-ups if there’s no reply.

For managed campaigns and Excel exports, use Python 3.11+ and install the dependencies in the environment Codex uses.

```sh
python -m pip install "pydantic>=2.10,<3" "openpyxl>=3.1,<4" tzdata
```

## What you get

- **Drafts for review** with subject options, supporting evidence, a short rationale, and suggested timing.
- **Campaign reports** with a 12-sheet Excel workbook, a follow-up calendar, and individual Markdown review packets.
- **Local records** of message versions, approvals, restrictions, and reported outcomes.

US English is the default for drafts, instructions, and reports. Other languages are available on request. Approving the wording does not authorize sending. The local tools never send or schedule email.

Keep campaign data outside this public repository. The local database and reports can contain private information.

[Skill instructions](SKILL.md) · [Campaign setup](technical/usage.md) · [Editorial review](references/quality.md) · [Delivery controls](references/operations.md)
