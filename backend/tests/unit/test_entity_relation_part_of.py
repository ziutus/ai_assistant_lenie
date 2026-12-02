"""The "part of an organization" relation: a unit belongs to a larger formation (organization -> organization only)."""

from library.entity_relation_vocabulary import SYMMETRIC, VOCABULARY, allowed


def test_part_of_links_two_organizations_in_one_direction():
    assert "czesc_organizacji" in VOCABULARY
    assert allowed("czesc_organizacji", "organization", "organization")
    assert "czesc_organizacji" not in SYMMETRIC  # unit -> formation, never the reverse reading


def test_part_of_is_refused_for_people_and_countries():
    for pair in (("person", "organization"), ("organization", "person"), ("organization", "country"),
                 ("person", "person")):
        assert not allowed("czesc_organizacji", *pair)
