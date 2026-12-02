
import csv
import textwrap
from dataclasses import replace

import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
from matplotlib.patches import Rectangle
from matplotlib.ticker import StrMethodFormatter

from growth_model import DOLLARS, REFERRAL_CHANNEL, npv, project_partners
from model_inputs import Partner, Settings, UnitSettings, color_map, load_inputs

CSV_PATH = "sensitivity_results.csv"
POOL_PARTNERS = {"Voltrek", "Highland Electric Fleets"}
POOL_NAME = "Shared fleet pool"

def more_hours(unit: UnitSettings, hours: float) -> dict:
    return {
        "productive_hours": hours,
        "sessions_per_port": unit.sessions_per_port * hours / unit.productive_hours,
    }


def sensitivity_cases(unit: UnitSettings) -> list[tuple[str, dict]]:
    return [
        ("Current inputs", {}),
        ("2,000 productive hours", more_hours(unit, 2_000)),
        ("3,000 productive hours", more_hours(unit, 3_000)),
        ("125 kW", {"charger_kw": 125}),
        ("2 ports", {"ports_per_unit": 2}),
        ("7-year life", {"unit_life_years": 7}),
        ("10-year life, 10% residual", {"unit_life_years": 10, "unit_residual_share": 0.10}),
        ("125 kW, 2 ports, 2,000 h, 7-yr life",
         {"charger_kw": 125, "ports_per_unit": 2, "unit_life_years": 7, **more_hours(unit, 2_000)}),
    ]


def money(value: float) -> str:
    return f"-${-value:,.0f}" if value < 0 else f"${value:,.0f}"


def with_unit(settings: Settings, changes: dict) -> Settings:
    return replace(settings, unit=replace(settings.unit, **changes))


def describe(unit: UnitSettings) -> str:
    return (f"${unit.annual_fixed_cost:,.0f}/yr fixed | {unit.energy_capacity_kwh:,.0f} kWh/yr | "
            f"{unit.session_capacity:,.0f} sessions/yr")


def save_charts(partners: list[Partner], settings: Settings, medium_profits: dict[str, float]) -> None:
    hours = (1000, 1500, 2000, 2500, 3000)
    lives = (5, 7, 10)
    colors = color_map([REFERRAL_CHANNEL] + [partner.name for partner in partners])
    matrices = []
    for partner in partners:
        ratio = next(iter(partner.scenarios.values())).kwh_per_session
        matrix = []
        for life in lives:
            row = []
            for productive_hours in hours:
                unit = replace(settings.unit, unit_life_years=life, **more_hours(settings.unit, productive_hours))
                row.append(partner.cost_per_kwh + unit.annual_fixed_cost / unit.max_kwh_per_unit(ratio))
            matrix.append(row)
        matrices.append(matrix)

    nrows = (len(partners) + 1) // 2
    fig = plt.figure(figsize=(13, 3.25 * nrows + 5.6), layout="constrained")
    fig.suptitle("One fully used unit · Break-even price per kWh", fontsize=16)
    grid = fig.add_gridspec(nrows + 1, 2, height_ratios=[1] * nrows + [2])
    norm = Normalize(min(min(row) for m in matrices for row in m), max(max(row) for m in matrices for row in m))
    axes = []
    for index, (partner, matrix) in enumerate(zip(partners, matrices, strict=True)):
        ax = fig.add_subplot(grid[index // 2, index % 2])
        axes.append(ax)
        heatmap = ax.imshow(matrix, cmap="Blues", norm=norm, aspect="auto")
        price = partner.revenue_per_kwh
        color = colors[partner.name]
        ax.set_title(f"{partner.name} · Current ${price:.2f}/kWh", color=color, fontweight="bold")
        ax.set(xticks=range(len(hours)), yticks=range(len(lives)),
               xlabel="Productive hours per unit per year", ylabel="Unit life (years)")
        ax.set_xticklabels([f"{h:,}" for h in hours])
        ax.set_yticklabels(lives)
        for i, row in enumerate(matrix):
            for j, value in enumerate(row):
                label_color = "white" if norm(value) > 0.55 else "#111827"
                ax.text(j, i, f"${value:.2f}", ha="center", va="center", color=label_color)
                if value <= price:
                    ax.add_patch(Rectangle((j - 0.46, i - 0.43), 0.92, 0.86,
                                           fill=False, edgecolor="#238636", linewidth=2))

    scale = fig.colorbar(heatmap, ax=axes, shrink=0.8, format=StrMethodFormatter("${x:.2f}"))
    scale.set_label("Break-even price per kWh")

    ax = fig.add_subplot(grid[-1, :])
    cases = list(medium_profits)
    values = list(medium_profits.values())
    bars = ax.barh(range(len(cases)), values, color="#327890")
    ax.bar_label(bars, labels=[money(value) for value in values], padding=4, fontsize=9)
    ax.set_yticks(range(len(cases)), [textwrap.fill(case, 36) for case in cases])
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(DOLLARS)
    ax.axvline(0, color="gray", linewidth=1)
    ax.grid(axis="x", alpha=0.2)
    ax.set_axisbelow(True)
    ax.margins(x=0.18, y=0.05)
    ax.set_title(f"Medium scenario · {settings.years}-year cumulative profit by case\n"
                 "Heatmaps: outlined cells break even at the current price; sessions per port-hour stay constant",
                 pad=12)
    ax.set_xlabel("Cumulative profit, direct partners ($)")
    fig.savefig("sensitivity_charts.png", dpi=150)
    plt.close(fig)


def main() -> None:
    partners, scenarios, base = load_inputs()
    rows = []
    cases = [
        (case, changes)
        for case, changes in sensitivity_cases(base.unit)
        if not changes or with_unit(base, changes).unit != base.unit
    ]

    print("BREAK-EVEN FOR ONE FULLY USED UNIT (year-1 prices and costs)")
    print("Price needed to break even, with today's price in brackets\n")
    header = f"{'Case':<47}" + "".join(f"{p.name[:16]:>18}" for p in partners)
    print(header)
    for case, changes in cases:
        unit = with_unit(base, changes).unit
        cells = []
        for partner in partners:
            ratio = next(iter(partner.scenarios.values())).kwh_per_session
            max_kwh = unit.max_kwh_per_unit(ratio)
            needed = partner.cost_per_kwh + unit.annual_fixed_cost / max_kwh
            full_profit = max_kwh * (partner.revenue_per_kwh - partner.cost_per_kwh) - unit.annual_fixed_cost
            flag = "*" if needed <= partner.revenue_per_kwh else " "
            cells.append(f"${needed:.2f}{flag} (${partner.revenue_per_kwh:.2f})")
            rows.append([case, "full unit", partner.name, round(max_kwh), round(needed, 4), round(full_profit, 2), ""])
        print(f"{case:<47}" + "".join(f"{c:>18}" for c in cells))
    print("\n* = one full unit is profitable at today's price\n")

    years = list(range(base.start_year, base.start_year + base.years))
    print(f"PORTFOLIO PROFIT, {years[0]}-{years[-1]} (partners with cost inputs)\n")
    print(f"{'Case':<47}{'Unit':<58}" + "".join(f"{s.name + ' cumulative':>22}" for s in scenarios))
    def run_case(case: str, settings: Settings, case_partners: list[Partner]) -> float:
        cells = []
        medium_profit = 0.0
        for scenario in scenarios:
            yearly = [0.0] * len(years)
            projections, _ = project_partners(case_partners, scenario, settings)
            for partner_results in projections.values():
                for result in partner_results:
                    yearly[result.year - years[0]] += result.profit
            total, value = sum(yearly), npv(yearly, settings.discount_rate)
            cells.append(money(total))
            rows.append([case, scenario.name, "portfolio", "", "", round(total, 2), round(value, 2)])
            for partner, results in projections.items():
                profit = sum(result.profit for result in results)
                rows.append([case, scenario.name, partner, "", "", round(profit, 2), ""])
            if scenario.name == "Medium":
                medium_profit = total
        print(f"{case:<47}{describe(settings.unit):<58}" + "".join(f"{c:>22}" for c in cells))
        return medium_profit

    medium_profits = {
        case: run_case(case, with_unit(base, changes), partners) for case, changes in cases
    }
    target_partners = [p for p in partners if p.name in POOL_PARTNERS]
    if len(target_partners) > 1:
        pool_names = {p.unit_pool for p in target_partners}
        already_pooled = len(pool_names) == 1 and "" not in pool_names
        pool_label = "Dedicated units for Voltrek and Highland" if already_pooled else "Pool Voltrek and Highland"
        pool_name = "" if already_pooled else POOL_NAME
        comparison = [replace(p, unit_pool=pool_name) if p.name in POOL_PARTNERS else p for p in partners]
        medium_profits[pool_label] = run_case(pool_label, base, comparison)
        if cases[1:]:
            best_case, best_changes = max(cases[1:], key=lambda case: medium_profits[case[0]])
            combined_label = f"{pool_label} + {best_case}"
            medium_profits[combined_label] = run_case(combined_label, with_unit(base, best_changes), comparison)

    inflate = not base.inflate_fixed_cost_for_existing_units
    fixed_cost_label = "Inflate existing unit fixed costs" if inflate else "Lock existing unit fixed costs"
    medium_profits[fixed_cost_label] = run_case(
        fixed_cost_label, replace(base, inflate_fixed_cost_for_existing_units=inflate), partners
    )

    with open(CSV_PATH, "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["case", "scenario", "partner", "max_kwh_per_unit", "break_even_price",
                         "profit", f"npv_at_{base.discount_rate:.0%}"])
        writer.writerows(rows)
    save_charts(partners, base, medium_profits)
    print("Saved charts to sensitivity_charts.png")
    print(f"\nSaved results to {CSV_PATH}")


if __name__ == "__main__":
    main()