#!/usr/bin/env python3
"""Registry repair for institutions shared by many countries (library/country_institutions.py); dry-run by default.

Each step is idempotent:

1. An organization whose name is an institution WITH a country ("Ministerstwo Obrony Rosji",
   "Brytyjskie Ministerstwo Obrony") is renamed to "(institution) (country)"; duplicates of the same
   pair are merged into it. The old names stay as aliases.
2. An alias with a country that sits on a bare organization ("Ministerstwo Obrony Meksyku" on
   "Ministerstwo Obrony") moves to that country's organization.

Documents linked to a bare organization ("MSZ") are NOT touched: a name alone does not say which
country was meant. A NER refresh of the document re-attributes them mention by mention.

Run from backend/ (see imports/CLAUDE.md for the NAS connection recipe), dry-run first:
    python -X utf8 imports/fix_country_institution_orgs.py            # everything is executed, then rolled back
    python -X utf8 imports/fix_country_institution_orgs.py --apply
"""

import argparse
import logging

from sqlalchemy import select

from library.country_institutions import country_slug, entity_name, parse_name, resolve_institution_organization
from library.db.models import DocumentOrganization, Organization, OrganizationAlias, OrganizationCountry
from library.organization_location import COUNTRY_ORGANIZATION_TYPE
from library.organization_registry import add_alias
from library.organization_source_sync import merge_organizations, rename_organization

log = logging.getLogger("fix_country_institution_orgs")


def _documents(session, organization_id: int) -> int:
    return len(session.scalars(select(DocumentOrganization.id).where(
        DocumentOrganization.organization_id == organization_id)).all())


def _organizations(session) -> list[Organization]:
    return [org for org in session.scalars(select(Organization).order_by(Organization.id)).all()
            if org.organization_type != COUNTRY_ORGANIZATION_TYPE]


def _tie_to_country(session, organization: Organization, institution, country: str) -> None:
    if not organization.organization_type:
        organization.organization_type = institution.organization_type
    slug = country_slug(country)
    if slug and session.scalar(select(OrganizationCountry.id).where(
            OrganizationCountry.organization_id == organization.id,
            OrganizationCountry.country_slug == slug)) is None:
        session.add(OrganizationCountry(organization_id=organization.id, country_slug=slug, relation="based_in"))
    session.flush()


def fold_country_names(session) -> None:
    targets: dict[str, tuple] = {}
    for organization in _organizations(session):
        # Names already in the "(…)" form are their own target.
        name = organization.canonical_name
        parsed = parse_name(name)
        if parsed and parsed[1]:
            targets.setdefault(entity_name(parsed[0].canonical, parsed[1]), (*parsed, []))[2].append(organization.id)
    for target, (institution, country, ids) in sorted(targets.items()):
        keeper = session.scalar(select(Organization).where(Organization.canonical_name == target))
        if keeper is None:
            keeper = session.get(Organization, max(ids, key=lambda org_id: (_documents(session, org_id), -org_id)))
            log.info("rename #%s %r -> %r (%s documents)", keeper.id, keeper.canonical_name, target,
                     _documents(session, keeper.id))
            rename_organization(session, keeper, target)
        for org_id in ids:
            duplicate = session.get(Organization, org_id)
            if duplicate is None or duplicate.id == keeper.id:
                continue
            log.info("merge #%s %r -> #%s %r (%s documents)", duplicate.id, duplicate.canonical_name, keeper.id,
                     target, _documents(session, duplicate.id))
            merge_organizations(session, duplicate.id, keeper.id)
        _tie_to_country(session, keeper, institution, country)


def move_country_aliases(session) -> None:
    for organization in _organizations(session):
        own = parse_name(organization.canonical_name)
        if own is None or own[1]:
            continue
        for alias in session.scalars(select(OrganizationAlias).where(
                OrganizationAlias.organization_id == organization.id)).all():
            parsed = parse_name(alias.alias)
            if not parsed or not parsed[1]:
                continue
            institution, country = parsed
            target_name = entity_name(institution.canonical, country)
            text = alias.alias
            session.delete(alias)
            session.flush()
            session.expire(organization, ["aliases"])
            target = resolve_institution_organization(session, target_name,
                                                      {"institution": institution, "country": country})
            add_alias(session, target, text)
            log.info("move alias %r: #%s %r -> #%s %r", text, organization.id, organization.canonical_name,
                     target.id, target.canonical_name)


def repair(session) -> None:
    move_country_aliases(session)
    fold_country_names(session)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Execute everything and roll back (default)")
    mode.add_argument("--apply", action="store_true", help="Commit the changes")
    args = parser.parse_args()

    from library.config_loader import load_config
    load_config()
    from library.db.engine import get_session

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    session = get_session()
    try:
        repair(session)
        if args.apply:
            session.commit()
            log.info("Applied.")
        else:
            session.rollback()
            log.info("Dry-run: all changes rolled back.")
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
