"""A typographic apostrophe must not split a surname (document 11365: "Neil O’Brien")."""

from unittest.mock import MagicMock, patch

from library import ner_client

TEXT = "Byli ministrowie: Tim Loughton, Neil O’Brien. Cytat: ‘tak’."


def _service(url, json, timeout):
    sent = json["text"]
    start = sent.index("Neil")
    response = MagicMock()
    response.json.return_value = {"entities": [{
        "text": "Neil O'Brien", "label": "persName", "lemma": "Neil O'Brien", "start": start, "end": start + 12,
    }]}
    return response


def test_straight_apostrophe_is_sent_and_surface_keeps_the_original():
    with patch.object(ner_client, "_service_url", return_value="http://ner"), \
            patch.object(ner_client.requests, "post", side_effect=_service) as post:
        entities = ner_client.extract_entities(TEXT)

    assert post.call_args.kwargs["json"]["text"] == TEXT.replace("O’Brien", "O'Brien")
    assert [(e["text"], e["lemma"]) for e in entities] == [("Neil O’Brien", "Neil O'Brien")]
