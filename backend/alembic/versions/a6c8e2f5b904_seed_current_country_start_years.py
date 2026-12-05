"""Seed the reference start years shown for existing countries."""

from alembic import op

revision = "a6c8e2f5b904"
down_revision = "f8c2e4a6b901"
branch_labels = None
depends_on = None

# These are reference years for state formation, independence or restored statehood.
# Source: The World Factbook, Government → Independence, snapshot 144d6977b2b01ac1cbd220de754c0a005616760b:
# https://github.com/factbook/factbook.json/tree/144d6977b2b01ac1cbd220de754c0a005616760b
# Where the source lists several forms of the state, use the relevant entry (e.g. the FRG,
# the French Fifth Republic, or the restored independence of the Baltic states).
# The Korean states' formation and the unification of Vietnam are documented separately:
# https://www.europarl.europa.eu/RegData/etudes/BRIE/2022/733582/EPRS_BRI%282022%29733582_EN.pdf
# https://digitallibrary.un.org/record/3979563?ln=en
# ESH, ETH, PSE and TWN are left open where the snapshot yielded no suitable single year for this catalog.
_YEARS = (
    ("AFG", 1919), ("AGO", 1975), ("ALB", 1912), ("AND", 1278), ("ARE", 1971),
    ("ARG", 1816), ("ARM", 1991), ("ATG", 1981), ("AUS", 1901), ("AUT", 1945),
    ("AZE", 1991), ("BDI", 1962), ("BEL", 1830), ("BEN", 1960), ("BFA", 1960),
    ("BGD", 1971), ("BGR", 1908), ("BHR", 1971), ("BHS", 1973), ("BIH", 1992),
    ("BLR", 1991), ("BLZ", 1981), ("BOL", 1825), ("BRA", 1822), ("BRB", 1966),
    ("BRN", 1984), ("BTN", 1907), ("BWA", 1966), ("CAF", 1960), ("CAN", 1867),
    ("CHE", 1291), ("CHL", 1810), ("CHN", 1949), ("CIV", 1960), ("CMR", 1960),
    ("COD", 1960), ("COG", 1960), ("COL", 1810), ("COM", 1975), ("CPV", 1975),
    ("CRI", 1821), ("CUB", 1902), ("CYP", 1960), ("CZE", 1993), ("DEU", 1949),
    ("DJI", 1977), ("DMA", 1978), ("DNK", 1849), ("DOM", 1844), ("DZA", 1962),
    ("ECU", 1822), ("EGY", 1922), ("ERI", 1993), ("ESP", 1492), ("EST", 1991),
    ("FIN", 1917), ("FJI", 1970), ("FRA", 1958), ("FSM", 1986), ("GAB", 1960),
    ("GBR", 1801), ("GEO", 1991), ("GHA", 1957), ("GIN", 1958), ("GMB", 1965),
    ("GNB", 1973), ("GNQ", 1968), ("GRC", 1830), ("GRD", 1974), ("GTM", 1821),
    ("GUY", 1966), ("HND", 1821), ("HRV", 1991), ("HTI", 1804), ("HUN", 1918),
    ("IDN", 1945), ("IND", 1947), ("IRL", 1922), ("IRN", 1979), ("IRQ", 1932),
    ("ISL", 1918), ("ISR", 1948), ("ITA", 1861), ("JAM", 1962), ("JOR", 1946),
    ("JPN", 1947), ("KAZ", 1991), ("KEN", 1963), ("KGZ", 1991), ("KHM", 1953),
    ("KIR", 1979), ("KNA", 1983), ("KOR", 1948), ("KWT", 1961), ("LAO", 1953),
    ("LBN", 1943), ("LBR", 1847), ("LBY", 1951), ("LCA", 1979), ("LIE", 1719),
    ("LKA", 1948), ("LSO", 1966), ("LTU", 1990), ("LUX", 1839), ("LVA", 1991),
    ("MAR", 1956), ("MCO", 1419), ("MDA", 1991), ("MDG", 1960), ("MDV", 1965),
    ("MEX", 1810), ("MHL", 1986), ("MKD", 1991), ("MLI", 1960), ("MLT", 1964),
    ("MMR", 1948), ("MNE", 2006), ("MNG", 1921), ("MOZ", 1975), ("MRT", 1960),
    ("MUS", 1968), ("MWI", 1964), ("MYS", 1957), ("NAM", 1990), ("NER", 1960),
    ("NGA", 1960), ("NIC", 1821), ("NLD", 1581), ("NOR", 1905), ("NPL", 1768),
    ("NRU", 1968), ("NZL", 1907), ("OMN", 1650), ("PAK", 1947), ("PAN", 1903),
    ("PER", 1821), ("PHL", 1946), ("PLW", 1994), ("PNG", 1975), ("POL", 1918),
    ("PRK", 1948), ("PRT", 1143), ("PRY", 1811), ("QAT", 1971), ("ROU", 1877),
    ("RUS", 1991), ("RWA", 1962), ("SAU", 1932), ("SDN", 1956), ("SEN", 1960),
    ("SGP", 1965), ("SLB", 1978), ("SLE", 1961), ("SLV", 1821), ("SMR", 301),
    ("SOM", 1960), ("SRB", 2006), ("SSD", 2011), ("SUR", 1975), ("SVK", 1993),
    ("SVN", 1991), ("SWE", 1523), ("SWZ", 1968), ("SYC", 1976), ("SYR", 1946),
    ("TCD", 1960), ("TGO", 1960), ("THA", 1238), ("TJK", 1991), ("TKM", 1991),
    ("TLS", 2002), ("TON", 1970), ("TTO", 1962), ("TUN", 1956), ("TUR", 1923),
    ("TUV", 1978), ("TZA", 1964), ("UGA", 1962), ("UKR", 1991), ("URY", 1825),
    ("USA", 1776), ("UZB", 1991), ("VAT", 1929), ("VCT", 1979), ("VEN", 1811),
    ("VNM", 1976), ("VUT", 1980), ("WSM", 1962), ("XKX", 2008), ("YEM", 1990),
    ("ZAF", 1910), ("ZMB", 1964), ("ZWE", 1980),
)


def _values():
    return ", ".join(f"('{code}', {year})" for code, year in _YEARS)


def upgrade():
    op.execute(f"""
        UPDATE countries AS country
        SET valid_from = make_date(seed.start_year, 1, 1), valid_from_precision = 'year'
        FROM (VALUES {_values()}) AS seed(map_code, start_year)
        WHERE country.map_code = seed.map_code AND country.entity_kind IN ('state', 'disputed')
          AND country.valid_from IS NULL AND country.valid_to IS NULL
    """)


def downgrade():
    op.execute(f"""
        UPDATE countries AS country
        SET valid_from = NULL, valid_from_precision = NULL
        FROM (VALUES {_values()}) AS seed(map_code, start_year)
        WHERE country.map_code = seed.map_code AND country.entity_kind IN ('state', 'disputed')
          AND country.valid_from = make_date(seed.start_year, 1, 1) AND country.valid_from_precision = 'year'
          AND country.valid_to IS NULL
    """)
