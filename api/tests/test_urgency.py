from api.product import urgency


def test_urgent_and_whatsapp():
    assert urgency.detect(["it is very urgent, message me on WhatsApp"]) == ["urgent", "whatsapp"]


def test_hinglish_and_callback():
    assert urgency.detect(["bahut zaroori hai, mujhe call karna"]) == ["urgent", "callback"]


def test_nothing():
    assert urgency.detect(["just checking your opening hours"]) == []


def test_only_caller_counts():
    turns = [{"who": "agent", "text": "Is this urgent?"}, {"who": "caller", "text": "no, whenever"}]
    assert urgency.detect_from_turns(turns) == []
    assert urgency.caller_said(turns) == "no, whenever"
