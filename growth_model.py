"""Project direct charging profitability and fleet referral revenue from CSV inputs."""

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass
from itertools import accumulate

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

from model_inputs import GrowthScenario, Partner, Settings, color_map, load_inputs

CSV_PATH = "growth_projection.csv"
REFERRAL_CHANNEL = "Fleet (Mass Fleet Advisor)"
DOLLARS = FuncFormatter(lambda x, _: f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}")


@dataclass
class YearResult:
    scenario: str
    partner: str
    year: int
    evs: float
    sessions: float
    kwh: float
    units: int | None
    revenue: float
    cost: float
    profit: float
    unit_pool: str


@dataclass
class PoolResult:
    name: str
    year: int
    sessions: float
    kwh: float
    units: int
    fixed_cost: float


def project_referral_revenue(scenario: GrowthScenario, settings: Settings) -> list[float]:
    fleet_counts = scenario.new_referred_fleets
    if len(fleet_counts) != settings.years:
        raise ValueError(f"{scenario.name} needs one referral fleet count per forecast year.")

    revenue = []
    carryover = settings.referral_carryover_share
    for offset, new_fleets in enumerate(fleet_counts):
        price = settings.referral_price * (1 + scenario.price_growth) ** offset
        prior_fleets = fleet_counts[offset - 1] if offset else 0
        fleet_equivalents = new_fleets * (1 - carryover) + prior_fleets * carryover
        sessions = fleet_equivalents * scenario.evs_per_referred_fleet * scenario.sessions_per_referred_ev
        revenue.append(sessions * price)

    return revenue


def project_partners(
    partners: list[Partner], scenario: GrowthScenario, settings: Settings,
) -> tuple[dict[str, list[YearResult]], list[PoolResult]]:
    results: dict[str, list[YearResult]] = {partner.name: [] for partner in partners}
    pools = []
    unit = settings.unit
    deployed_costs: dict[tuple[bool, str], list[float]] = defaultdict(list)

    for offset in range(settings.years):
        year = settings.start_year + offset
        price_multiplier = (1 + scenario.price_growth) ** offset
        inflation = (1 + scenario.cost_inflation) ** offset
        active = defaultdict(list)
        for partner in partners:
            if year < partner.start_year:
                continue

            direct = partner.scenarios[scenario.name]
            years_live = year - partner.start_year
            evs = direct.evs_served_per_year * (1 + scenario.ev_growth) ** years_live
            session_multiplier = (1 + scenario.sessions_per_ev_growth) ** years_live
            sessions = evs * direct.sessions_per_ev * session_multiplier
            kwh = evs * direct.kwh_per_ev_per_year * session_multiplier
            pool_key = (bool(partner.unit_pool), partner.unit_pool or partner.name)
            active[pool_key].append((partner, evs, sessions, kwh))

        for (shared, name), members in active.items():
            total_sessions = sum(member[2] for member in members)
            total_kwh = sum(member[3] for member in members)
            units = unit.units_needed(total_sessions, total_kwh)
            fixed_cost = units * unit.annual_fixed_cost * inflation
            if not settings.inflate_fixed_cost_for_existing_units:
                costs = deployed_costs[shared, name]
                # If demand drops, retire the latest units first.
                del costs[units:]
                costs.extend([unit.annual_fixed_cost * inflation] * (units - len(costs)))
                fixed_cost = sum(costs)
            if shared:
                pools.append(PoolResult(name, year, total_sessions, total_kwh, units, fixed_cost))

            for partner, evs, sessions, kwh in members:
                price = partner.revenue_per_kwh * price_multiplier
                revenue = kwh * price
                if shared:
                    share = kwh / total_kwh if total_kwh else 1 / len(members)
                    cost = fixed_cost * share + kwh * partner.cost_per_kwh * inflation
                elif settings.inflate_fixed_cost_for_existing_units:
                    cost = (units * unit.annual_fixed_cost + kwh * partner.cost_per_kwh) * inflation
                else:
                    cost = fixed_cost + kwh * partner.cost_per_kwh * inflation
                results[partner.name].append(YearResult(
                    scenario.name, partner.name, year, evs, sessions, kwh,
                    None if shared else units, revenue, cost, revenue - cost, partner.unit_pool,
                ))

    return results, pools


def project(partner: Partner, scenario: GrowthScenario, settings: Settings) -> list[YearResult]:
    """Project a partner in isolation. Use project_partners for shared capacity."""
    return project_partners([partner], scenario, settings)[0][partner.name]


def npv(cash_flows: list[float], rate: float) -> float:
    # End-of-year convention, so year 1 is discounted one period
    return sum(cf / (1 + rate) ** (t + 1) for t, cf in enumerate(cash_flows))


def print_unit_assumptions(settings: Settings) -> None:
    unit = settings.unit
    print("Unit assumptions")
    print("  Inflate fixed cost for existing units: "
          + ("yes" if settings.inflate_fixed_cost_for_existing_units else "no"))
    print(f"  Price ${unit.unit_price:,.0f} over {unit.unit_life_years:g} years, "
          f"{unit.unit_residual_share:.0%} residual = ${unit.annual_fixed_cost:,.0f}/year")
    print(f"  {unit.charger_kw:g} kW x {unit.productive_hours:,.0f} productive hours = "
          f"{unit.energy_capacity_kwh:,.0f} kWh/year")
    print(f"  {unit.ports_per_unit} port(s) x {unit.sessions_per_port:,.0f} sessions = "
          f"{unit.session_capacity:,.0f} sessions/year")


def main() -> None:
    parser = argparse.ArgumentParser(description="Revenue and profitability forecast.")
    parser.add_argument("--show", action="store_true", help="Display the charts in a window.")
    args = parser.parse_args()

    partners, scenarios, settings = load_inputs()
    print_unit_assumptions(settings)
    years = list(range(settings.start_year, settings.start_year + settings.years))
    chart_scenario = next((s.name for s in scenarios if s.name == "Medium"), scenarios[len(scenarios) // 2].name)
    colors = color_map([REFERRAL_CHANNEL] + [p.name for p in partners])
    all_results: list[YearResult] = []
    all_pools: list[tuple[str, PoolResult]] = []
    portfolio_profit: dict[str, list[float]] = {}
    portfolio_revenue: dict[str, list[float]] = {}
    revenue_breakdown: dict[str, dict[str, list[float]]] = {}

    for scenario in scenarios:
        print(f"\n{'=' * 78}\n{scenario.name.upper()} GROWTH SCENARIO\n{'=' * 78}")

        totals = {year: {"revenue": 0.0, "cost": 0.0, "profit": 0.0} for year in years}

        revenue_breakdown[scenario.name] = {}
        if settings.include_referral_revenue:
            revenue_breakdown[scenario.name][REFERRAL_CHANNEL] = project_referral_revenue(scenario, settings)

        projections, pools = project_partners(partners, scenario, settings)
        all_pools.extend((scenario.name, pool) for pool in pools)
        for partner in partners:
            results = projections[partner.name]
            all_results.extend(results)
            revenue_by_year = {r.year: r.revenue for r in results}
            revenue_breakdown[scenario.name][partner.name] = [revenue_by_year.get(year, 0) for year in years]

            first_profitable = next((r.year for r in results if r.profit > 0), None)
            print(f"\n{partner.name} | {partner.partner_type} | "
                  f"first profitable year: {first_profitable or 'not within projection'}")

            for r in results:
                totals[r.year]["revenue"] += r.revenue
                totals[r.year]["cost"] += r.cost
                totals[r.year]["profit"] += r.profit
                capacity = f"pool {r.unit_pool}" if r.unit_pool else f"{r.units} unit(s)"
                print(
                    f"  {r.year} | {r.evs:6.0f} EVs | {r.sessions:7,.0f} sessions | {r.kwh:9,.0f} kWh | "
                    f"{capacity} | Revenue ${r.revenue:>10,.0f} | Cost ${r.cost:>10,.0f} | "
                    f"Profit ${r.profit:>10,.0f}"
                )

        if pools:
            print("\nShared unit pools")
            for pool in pools:
                print(f"  {pool.year} | {pool.name} | {pool.units} unit(s) | "
                      f"{pool.sessions:,.0f} sessions | {pool.kwh:,.0f} kWh | "
                      f"Fixed cost ${pool.fixed_cost:,.0f}")

        yearly_profit = [totals[year]["profit"] for year in years]
        portfolio_profit[scenario.name] = yearly_profit

        print("\nProfitability totals (partners with cost inputs)")
        cumulative = 0.0
        for year in years:
            cumulative += totals[year]["profit"]
            print(
                f"  {year} | Revenue ${totals[year]['revenue']:>10,.0f} | Cost ${totals[year]['cost']:>10,.0f} | "
                f"Profit ${totals[year]['profit']:>10,.0f} | Cumulative ${cumulative:>10,.0f}"
            )
        print(f"  {settings.years}-year NPV of profit at {settings.discount_rate:.0%}: ${npv(yearly_profit, settings.discount_rate):,.0f}")

        breakdown = revenue_breakdown[scenario.name]
        annual_revenue = [sum(amounts) for amounts in zip(*breakdown.values(), strict=True)]
        portfolio_revenue[scenario.name] = annual_revenue
        print("\nRevenue forecast")
        print(f"{'Channel':<30}" + "".join(f"{year:>12}" for year in years))
        for channel, amounts in (*breakdown.items(), ("Portfolio revenue", annual_revenue)):
            print(f"{channel:<30}" + "".join(f"{amount:>12,.0f}" for amount in amounts))
        print(f"  {settings.years}-year revenue: ${sum(annual_revenue):,.0f}")

    with open(CSV_PATH, "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["scenario", "partner", "year", "evs", "sessions", "kwh", "units", "revenue", "cost", "profit",
                         "row_type", "unit_pool", "pool_fixed_cost"])
        for r in all_results:
            writer.writerow([r.scenario, r.partner, r.year, round(r.evs, 1), round(r.sessions, 1), round(r.kwh, 1),
                             r.units, round(r.revenue, 2), round(r.cost, 2), round(r.profit, 2),
                             "partner", r.unit_pool, ""])
        for scenario, pool in all_pools:
            writer.writerow([scenario, "", pool.year, "", round(pool.sessions, 1), round(pool.kwh, 1),
                             pool.units, "", "", "", "unit_pool", pool.name, round(pool.fixed_cost, 2)])
        for scenario, breakdown in revenue_breakdown.items():
            revenue_only_rows = []
            if REFERRAL_CHANNEL in breakdown:
                revenue_only_rows.append((REFERRAL_CHANNEL, breakdown[REFERRAL_CHANNEL]))
            revenue_only_rows.append(("Portfolio total", portfolio_revenue[scenario]))
            for channel, amounts in revenue_only_rows:
                for year, revenue in zip(years, amounts, strict=True):
                    writer.writerow([scenario, channel, year, "", "", "", "", round(revenue, 2), "", "", "revenue", "", ""])

    print(f"\nSaved full projection to {CSV_PATH}")

    fig, (annual_ax, cumulative_ax, partner_ax) = plt.subplots(1, 3, figsize=(17, 5), layout="constrained")

    for scenario in scenarios:
        profits = portfolio_profit[scenario.name]
        annual_ax.plot(years, profits, marker="o", label=scenario.name)
        cumulative_ax.plot(years, list(accumulate(profits)), marker="o", label=scenario.name)

    bar_width = 0.8 / len(partners)
    for i, partner in enumerate(partners):
        partner_profits = {r.year: r.profit for r in all_results if r.scenario == chart_scenario and r.partner == partner.name}
        heights = [partner_profits.get(year, 0) for year in years]
        offsets = [year - 0.4 + bar_width * (i + 0.5) for year in years]
        partner_ax.bar(offsets, heights, width=bar_width, label=partner.name, color=colors[partner.name])

    annual_ax.set(title="Annual profit (costed partners)", xlabel="Year", ylabel="Profit ($)")
    cumulative_ax.set(title="Cumulative profit (costed partners)", xlabel="Year", ylabel="Cumulative profit ($)")
    partner_ax.set(title=f"Profit by partner ({chart_scenario} scenario)", xlabel="Year", ylabel="Profit ($)")

    for ax in (annual_ax, cumulative_ax, partner_ax):
        ax.axhline(0, color="gray", linestyle="--", linewidth=1)
        ax.set_xticks(years)
        ax.yaxis.set_major_formatter(DOLLARS)
        ax.legend(fontsize=8)

    fig.savefig("growth_charts.png", dpi=150)

    revenue_fig, (annual_revenue_ax, cumulative_revenue_ax, channel_ax) = plt.subplots(
        1, 3, figsize=(17, 5), layout="constrained"
    )
    for scenario, amounts in portfolio_revenue.items():
        annual_revenue_ax.plot(years, amounts, marker="o", label=scenario)
        cumulative_revenue_ax.plot(years, list(accumulate(amounts)), marker="o", label=scenario)

    chart_revenue = revenue_breakdown[chart_scenario]
    bar_width = 0.8 / len(chart_revenue)
    for index, (channel, amounts) in enumerate(chart_revenue.items()):
        positions = [year - 0.4 + bar_width * (index + 0.5) for year in years]
        channel_ax.bar(positions, amounts, width=bar_width, label=channel, color=colors[channel])

    annual_revenue_ax.set_title("Annual portfolio revenue")
    cumulative_revenue_ax.set_title("Cumulative portfolio revenue")
    channel_ax.set_title(f"Annual revenue by channel ({chart_scenario} scenario)")
    for ax in (annual_revenue_ax, cumulative_revenue_ax, channel_ax):
        ax.set(xlabel="Year", ylabel="Revenue ($)", xticks=years)
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_formatter(DOLLARS)
        ax.legend(fontsize=8)

    revenue_fig.savefig("total_growth_charts.png", dpi=150)

    if args.show:
        plt.show()
    plt.close(fig)
    plt.close(revenue_fig)


if __name__ == "__main__":
    main()