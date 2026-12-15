"""ONE real test call, to your own phones. Rings OWNER_PHONE; pressing 1 dials LEAD_PHONE through the press1 Function.

Refuses unless BRIDGE_LIVE=1, PRESS1_URL is set, both phones are Australian numbers, and --yes is passed.
Keys come from environment variables (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN) your password manager fills. See SKILL.md.
"""
import os
import sys

import lead_bridge as lb
from lead_bridge import au_phone


def main(argv=None):
    argv = sys.argv if argv is None else argv
    need = ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_NUMBER", "OWNER_PHONE", "LEAD_PHONE", "PRESS1_URL"]
    missing = [k for k in need if not lb.env(k)]
    if "--yes" not in argv or lb.env("BRIDGE_LIVE") != "1" or missing:
        sys.exit(f"refused: needs --yes, BRIDGE_LIVE=1 and {missing or 'all set'}")
    owner, lead = au_phone(lb.env("OWNER_PHONE")), au_phone(lb.env("LEAD_PHONE"))
    if not owner or not lead or not au_phone(lb.env("TWILIO_NUMBER")):
        sys.exit("refused: owner, lead and caller ID must be Australian numbers")
    os.environ.update({"BRIDGE_ENABLED": "1", "OWNER_PHONE": owner})
    status, _ = lb.new_lead({"name": "Test Lead", "phone": lead})
    lead_state = next(iter(lb.LEADS.values()))
    print(f"form {status}; owner call: {lead_state['status']}")


if __name__ == "__main__":
    main()
