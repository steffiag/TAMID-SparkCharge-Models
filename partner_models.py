"""Compare year-1 annual cost and profit for the direct partners, using the units each volume actually needs."""

import argparse

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, StrMethodFormatter

from model_inputs import DirectScenario, Partner, UnitSettings, color_map, load_inputs

DOLLARS = FuncFormatter(lambda x, _: f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}")
POINTS = 600


def money(value: float) -> str:
    return f"-${-value:,.0f}" if value < 0 else f"${value:,.0f}"


def units_for(unit: UnitSettings, kwh: float, kwh_per_session: float) -> int:
    return unit.units_needed(kwh / kwh_per_session, kwh)


def annual_revenue(partner: Partner, kwh: float) -> float:
    return kwh * partner.revenue_per_kwh


def annual_cost(partner: Partner, unit: UnitSettings, kwh: float, kwh_per_session: float) -> float:
    return units_for(unit, kwh, kwh_per_session) * unit.annual_fixed_cost + kwh * partner.cost_per_kwh


def annual_profit(partner: Partner, unit: UnitSettings, kwh: float, kwh_per_session: float) -> float:
    return annual_revenue(partner, kwh) - annual_cost(partner, unit, kwh, kwh_per_session)


def typical_kwh_per_session(partner: Partner) -> float:
    ratios = sorted(s.kwh_per_session for s in partner.scenarios.values())
    return ratios[len(ratios) // 2]


def full_unit_summary(partner: Partner, unit: UnitSettings, kwh_per_session: float) -> str:
    max_kwh = unit.max_kwh_per_unit(kwh_per_session)
    margin = partner.revenue_per_kwh - partner.cost_per_kwh
    best_profit = max_kwh * margin - unit.annual_fixed_cost
    break_even_kwh = unit.annual_fixed_cost / margin if margin > 0 else float("inf")
    break_even_price = partner.cost_per_kwh + unit.annual_fixed_cost / max_kwh
    return (f"  One full unit: {max_kwh:,.0f} kWh/year, profit {money(best_profit)}. "
            f"Break-even needs {break_even_kwh:,.0f} kWh per unit, or a price of "
            f"${break_even_price:.2f}/kWh at full use (now ${partner.revenue_per_kwh:.2f}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Year-1 cost and profit by partner.")
    parser.add_argument("--no-show", action="store_true", help="Save the chart without opening a window.")
    args = parser.parse_args()

    partners, _, settings = load_inputs()
    unit = settings.unit
    colors = color_map(["Fleet (Mass Fleet Advisor)"] + [p.name for p in partners])
    max_kwh = max(s.annual_kwh() for p in partners for s in p.scenarios.values())

    fig, (cost_ax, profit_ax) = plt.subplots(1, 2, figsize=(13, 5), layout="constrained")

    for partner in partners:
        color = colors[partner.name]
        ratio = typical_kwh_per_session(partner)
        # Each line stops a little past that partner's own volumes, but always shows one full unit
        line_end = max(1.2 * max(s.annual_kwh() for s in partner.scenarios.values()),
                       1.1 * unit.max_kwh_per_unit(ratio))
        kwh_grid = [line_end * i / POINTS for i in range(1, POINTS + 1)]

        # Steps in the lines are where another unit becomes necessary
        costs = [annual_cost(partner, unit, kwh, ratio) for kwh in kwh_grid]
        profits = [annual_profit(partner, unit, kwh, ratio) for kwh in kwh_grid]
        cost_ax.plot(kwh_grid, costs, label=partner.name, color=color, linewidth=1.2)
        profit_ax.plot(kwh_grid, profits, label=partner.name, color=color, linewidth=1.2)

        print(f"\n{partner.name} | {partner.partner_type} | {ratio:,.0f} kWh/session")
        print(full_unit_summary(partner, unit, ratio))

        scenario: DirectScenario
        for scenario in partner.scenarios.values():
            kwh = scenario.annual_kwh()
            units = units_for(unit, kwh, scenario.kwh_per_session)
            revenue = annual_revenue(partner, kwh)
            cost = annual_cost(partner, unit, kwh, scenario.kwh_per_session)
            profit = revenue - cost

            cost_ax.scatter(kwh, cost, color=color, zorder=3)
            profit_ax.scatter(kwh, profit, color=color, zorder=3)
            if kwh > max_kwh * 0.15:  # label only points that don't pile up near zero
                profit_ax.annotate(f"{scenario.name} ({units} units)", (kwh, profit), xytext=(0, 10),
                                   textcoords="offset points", ha="center", fontsize=8,
                                   bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.5})

            print(f"  {scenario.name:6} | {kwh:9,.0f} kWh | {units} unit(s) | Revenue ${revenue:>9,.0f} | "
                  f"Cost ${cost:>9,.0f} | Profit {money(profit):>9}")

    cost_ax.set(title="Year-1 cost with dedicated units", xlabel="Energy delivered per year (kWh)",
                ylabel="Annual cost ($)")
    profit_ax.set(title="Year-1 profit with dedicated units", xlabel="Energy delivered per year (kWh)",
                  ylabel="Annual profit ($)")
    profit_ax.axhline(0, color="gray", linestyle="--", linewidth=1, label="Break even")
    for ax in (cost_ax, profit_ax):
        ax.yaxis.set_major_formatter(DOLLARS)
        ax.xaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
        ax.legend(fontsize=8)

    fig.savefig("partner_charts.png", dpi=150)
    if not args.no_show:
        plt.show()
    plt.close(fig)


if __name__ == "__main__":
    main()