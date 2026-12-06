"""Slack reply reader: parsing and selection only. No Chrome, no network."""
from datetime import datetime

from app import loops, slack

NB = "\xa0\xa0"
THREAD = (
    "Thread\nBays\nAGENT  Nov 25th at 5:45 AM\n\n Bays — Codex Entry\n4. Loops\nClosed\n"
    "LOOP-1795565735430-YZBO — fabrication set generated, 20 of 20.\nAdvanced\nLOOP-1795804583572-5YF9 — still waiting.\n"
    f"\nJason Bays\n{NB}Nov 26th at 8:00 AM\n\nPlease close E12E with proof.\n"
    f"\nKavin G N\n{NB}Nov 26th at 8:40 AM\n\n@Jason Bays\nLOOP-1795632596071-E12E closing this loop.\nProof: PLAN.md\n1\nReply…\n"
)


def test_convo_url():
    assert slack.convo_url("https://bayshorizonnetwork.slack.com/archives/C0BN30RU3UK/p1796137547057289") == \
        "https://bayshorizonnetwork.slack.com/messages/C0BN30RU3UK/convo/C0BN30RU3UK-1796137547.057289"
    assert slack.convo_url("https://airtable.com/x") is None


def test_reply_for_prefers_my_message_then_bays_closed_line():
    assert slack.reply_for(THREAD, "LOOP-1795632596071-E12E") == "@Jason Bays\nLOOP-1795632596071-E12E closing this loop.\nProof: PLAN.md"
    assert slack.reply_for(THREAD, "LOOP-1795565735430-YZBO") == "Closed by Bays: fabrication set generated, 20 of 20."
    assert slack.reply_for(THREAD, "LOOP-1795804583572-5YF9") == ""  # only advanced, never closed


def test_todo_picks_recent_unread_done_loops_with_a_thread():
    now = datetime.fromisoformat("2026-12-05T10:00:00+05:30")
    s = "https://bayshorizonnetwork.slack.com/archives/C1/p1796137547057289"
    def it(id_, **kw):
        return {**loops._blank(id_, "loop", "dashboard", "x"), "closed": True, "slack": s, "closed_on": "2026-12-01T00:00:00Z", **kw}
    data = {"items": {i["id"]: i for i in [
        it("LOOP-1-AAAA"),
        it("LOOP-1-BBBB", close_msg="already"),
        it("LOOP-1-CCCC", slack_checked="2026-12-04"),
        it("LOOP-1-DDDD", closed_on="2026-10-01T00:00:00Z"),
        dict(it("LOOP-1-EEEE"), closed=False),
    ]}}
    assert [i["id"] for i in slack.todo(data, now)] == ["LOOP-1-AAAA"]
