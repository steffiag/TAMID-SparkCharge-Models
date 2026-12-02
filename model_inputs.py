import csv
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path

INPUT_PATH = Path(__file__).with_name("sparkcharge_model_inputs(Model Inputs).csv")

# One color per channel, used by every chart so a partner keeps its color across figures
CHANNEL_COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
                  "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]


def color_map(names: list[str]) -> dict[str, str]:
    return {name: CHANNEL_COLORS[i % len(CHANNEL_COLORS)] for i, name in enumerate(names)}


@dataclass(frozen=True)
class UnitSettings:
    """What one mobile charging unit costs and can deliver in a year.

    Defaults reproduce the original model: $200k unit over 5 years = $40k/year,
    80 kW for 1,000 productive hours = 80,000 kWh/year, and a 3,000-session cap.
    """
    unit_price: float = 200_000
    unit_life_years: float = 5
    unit_residual_share: float = 0.0
    charger_kw: float = 80
    productive_hours: float = 1_000
    ports_per_unit: int = 1
    sessions_per_port: float = 3_000

    @property
    def annual_fixed_cost(self) -> float:
        return self.unit_price * (1 - self.unit_residual_share) / self.unit_life_years

    @property
    def session_capacity(self) -> float:
        return self.ports_per_unit * self.sessions_per_port

    @property
    def energy_capacity_kwh(self) -> float:
        # Ports share the unit's total power, so they add sessions, not energy
        return self.charger_kw * self.productive_hours

    def units_needed(self, sessions: float, kwh: float) -> int:
        # Small tolerance so a unit used exactly at capacity isn't rounded up to two
        by_sessions = ceil(sessions / self.session_capacity - 1e-9)
        by_energy = ceil(kwh / self.energy_capacity_kwh - 1e-9)
        return max(1, by_sessions, by_energy)

    def max_kwh_per_unit(self, kwh_per_session: float) -> float:
        return min(self.session_capacity * kwh_per_session, self.energy_capacity_kwh)


FIXED_COST_INFLATION_ROW = "Inflate fixed cost for existing units"

UNIT_SETTING_ROWS = {
    "Unit price": "unit_price",
    "Unit life (years)": "unit_life_years",
    "Unit residual value share": "unit_residual_share",
    "Charger power (kW)": "charger_kw",
    "Productive hours / unit / year": "productive_hours",
    "Ports / unit": "ports_per_unit",
    "Sessions / port / year": "sessions_per_port",
}


@dataclass(frozen=True)
class DirectScenario:
    name: str
    evs_served_per_year: int
    sessions_per_ev: float
    kwh_per_ev_per_year: float

    def annual_kwh(self) -> float:
        return self.evs_served_per_year * self.kwh_per_ev_per_year

    def annual_sessions(self) -> float:
        return self.evs_served_per_year * self.sessions_per_ev

    @property
    def kwh_per_session(self) -> float:
        return self.kwh_per_ev_per_year / self.sessions_per_ev


@dataclass
class Partner:
    name: str
    partner_type: str
    start_year: int
    cost_per_kwh: float
    revenue_per_kwh: float
    scenarios: dict[str, DirectScenario] = field(default_factory=dict, compare=False)
    unit_pool: str = ""


@dataclass(frozen=True)
class GrowthScenario:
    name: str
    ev_growth: float
    sessions_per_ev_growth: float
    price_growth: float
    cost_inflation: float
    new_referred_fleets: tuple[int, ...]
    evs_per_referred_fleet: int
    sessions_per_referred_ev: int


@dataclass(frozen=True)
class Settings:
    start_year: int
    years: int
    referral_price: float
    referral_carryover_share: float
    discount_rate: float
    unit: UnitSettings = UnitSettings()
    inflate_fixed_cost_for_existing_units: bool = True
    include_referral_revenue: bool = True


def number(value: str) -> float:
    return float(value.replace("$", "").replace(",", "").strip())


def percent(value: str) -> float:
    # Accepts "15%" or 0.15, depending on how the spreadsheet was exported
    value = value.strip()
    if value.endswith("%"):
        return number(value.removesuffix("%")) / 100
    return number(value)


def load_unit_settings(values: dict[str, str]) -> UnitSettings:
    overrides = {}
    for label, attribute in UNIT_SETTING_ROWS.items():
        if values.get(label):
            raw = values[label]
            overrides[attribute] = percent(raw) if attribute == "unit_residual_share" else number(raw)
    if "ports_per_unit" in overrides:
        overrides["ports_per_unit"] = int(overrides["ports_per_unit"])
    return UnitSettings(**overrides)


def warn_on_legacy_columns(row: dict[str, str], scenario: DirectScenario, unit: UnitSettings, warned: set[str]) -> None:
    """The old per-partner fixed cost and capacity columns are now computed from the unit settings."""
    checks = {
        "Fixed cost / unit / year": unit.annual_fixed_cost,
        "Sessions / unit / year": unit.max_kwh_per_unit(scenario.kwh_per_session) / scenario.kwh_per_session,
    }
    for column, computed in checks.items():
        if not row.get(column) or column in warned:
            continue
        sheet_value = number(row[column])
        if abs(sheet_value - computed) > max(1.0, 0.01 * computed):
            print(f"Note: '{column}' in the sheet ({sheet_value:,.0f}) differs from the value computed from "
                  f"the unit settings ({computed:,.0f}). The computed value is used.")
            warned.add(column)


def load_inputs(path: Path = INPUT_PATH) -> tuple[list[Partner], list[GrowthScenario], Settings]:
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp1252")

    rows = [[cell.strip() for cell in row] for row in csv.reader(content.splitlines())]
    rows = [row for row in rows if any(row)]
    direct_start = next(i for i, row in enumerate(rows) if row[:2] == ["Partner", "Partner type"])
    growth_title = next(i for i, row in enumerate(rows) if row[0].startswith("Growth scenarios"))
    settings_start = next(i for i, row in enumerate(rows) if row[:2] == ["Shared settings", "Value"])

    # Settings first, because the unit settings are needed to check the partner rows
    values = {row[0]: row[1] for row in rows[settings_start + 1:]}
    inflate = values.get(FIXED_COST_INFLATION_ROW, "").casefold() or "yes"
    if inflate not in {"yes", "no"}:
        raise ValueError(f'{FIXED_COST_INFLATION_ROW} must be "yes" or "no".')
    include_referrals = values.get("Include fleet referral revenue", "").casefold() or "yes"
    if include_referrals not in {"yes", "no"}:
        raise ValueError('Include fleet referral revenue must be "yes" or "no".')
    referral_share = values.get("Referral share deferred to next year")
    if referral_share is None:
        # Older sheets specify carryover before the half-year adjustment.
        carryover = percent(values["Referral carryover share"]) / 2
    else:
        carryover = percent(referral_share)
    if not 0 <= carryover <= 1:
        raise ValueError("Referral share deferred to next year must be between 0% and 100%.")
    settings = Settings(
        int(values["Forecast start year"]), int(values["Forecast years"]),
        number(values["Referral price / session"]), carryover,
        percent(values["Discount rate"]), load_unit_settings(values), inflate == "yes",
        include_referrals == "yes",
    )

    partners: dict[str, Partner] = {}
    warned: set[str] = set()
    direct_header = rows[direct_start]
    for values_row in rows[direct_start + 1:growth_title]:
        row = dict(zip(direct_header, values_row))
        name = row["Partner"]
        partner = Partner(
            name, row["Partner type"], int(row["Start year"]),
            number(row["Cost / kWh"]), number(row["Revenue / kWh"]),
            unit_pool=row.get("Unit pool", ""),
        )
        existing = partners.setdefault(name, partner)
        if partner != existing:
            raise ValueError(f"{name}: partner type, start year, cost, price and unit pool must match across scenarios.")
        scenario_name = row["Scenario"]
        if scenario_name in existing.scenarios:
            raise ValueError(f"{name}: duplicate {scenario_name} scenario.")
        scenario = DirectScenario(
            scenario_name, int(row["Year 1 EVs"]), number(row["Sessions / EV / year"]),
            number(row["kWh / EV / year"]),
        )
        existing.scenarios[scenario_name] = scenario
        warn_on_legacy_columns(row, scenario, settings.unit, warned)

    growth_header = rows[growth_title + 1]
    fleet_column = next(column for column in growth_header if column.startswith("New referred fleets"))
    scenarios = []
    for values_row in rows[growth_title + 2:settings_start]:
        row = dict(zip(growth_header, values_row))
        scenarios.append(GrowthScenario(
            row["Scenario"], percent(row["EV growth"]), percent(row["Sessions / EV growth"]),
            percent(row["Price growth"]), percent(row["Cost inflation"]),
            tuple(int(count) for count in row[fleet_column].split(",")),
            int(row["EVs / referred fleet"]), int(row["Sessions / referred EV"]),
        ))

    return list(partners.values()), scenarios, settings