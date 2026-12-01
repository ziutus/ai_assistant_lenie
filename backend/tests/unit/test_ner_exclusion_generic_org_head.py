"""Doc 11299 (E081): the generic noun "koalicja" is excluded without hiding named coalitions.

"... odpowiedzi na to koalicja na rzecz przywrócenia praworządności w Jemenie poinformowała ..."
"Koalicja początkowo ogłosiła, że atak miał miejsce po południu ..."
"""

import pytest

from library.db.models import NerExclusion
from library.entity_service import is_excluded

EXCLUSIONS = [NerExclusion(entity_text="koalicja", entity_type="orgName", scope="global")]


@pytest.mark.parametrize("name", ["koalicja", "Koalicja"])
def test_bare_coalition_is_excluded(name):
    assert is_excluded(EXCLUSIONS, "orgName", name, author=None, document_id=11299)


@pytest.mark.parametrize("name", [
    "Koalicja na rzecz Przywrócenia Prawowitej Władzy w Jemenie",
    "koalicja na rzecz przywrócenia praworządności w Jemenie",
    "koalicja saudyjska",
    "Koalicja Obywatelska",
])
def test_named_coalitions_are_kept(name):
    assert not is_excluded(EXCLUSIONS, "orgName", name, author=None, document_id=11299)
