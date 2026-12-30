from sttloop.adjudicator_api import _parse_json_object, _normalize_result


def test_parse_fenced_json():
    obj = _parse_json_object('```json\n{"suggested_text":"bonjour","confidence":"medium","reason":"x","uncertain_tokens":[]}\n```')
    result = _normalize_result(obj)
    assert result['suggested_text'] == 'bonjour'
    assert result['confidence_label'] == 'medium'
    assert 0 < result['confidence'] < 1
