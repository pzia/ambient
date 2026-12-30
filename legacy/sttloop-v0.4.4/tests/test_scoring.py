from sttloop.scoring import normalize_text, disagreement

def test_normalize_fr():
    assert normalize_text("Bonjour, l’été !") == "bonjour l'été"

def test_disagreement_identity():
    assert disagreement("bonjour à tous", "Bonjour à tous.") == 0.0
