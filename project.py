"""
Name:        Sammy Wehbe
Course:      CS 230
Data:        Global Power Plant Database (World Resources Institute), filtered to
             six countries: Brazil, Canada, France, Germany, India, United Kingdom
             (11,323 plants, file: power_plants_6_countries.csv)
URL:         [paste your Streamlit Community Cloud URL here after deploying]
 
Description:
    "Grid Check" is an interactive data story for an energy-policy analyst who
    needs to compare how six countries generate electricity. The app answers
    four connected questions:
      1. Fuel Mix     - What is each country's capacity mix, and how renewable is it?
      2. Plant Map    - Where are the plants of a given fuel type, and which are the biggest?
      3. Performance  - Which fuels actually deliver energy (capacity factor), not just capacity?
      4. Owners       - Who owns the most generating capacity in a country?
    Users can save any view they like to a local CSV and review their saved
    views on the "Saved Views" page.
 
References:
    - WRI Global Power Plant Database: https://datasets.wri.org/dataset/globalpowerplantdatabase
    - Streamlit docs: https://docs.streamlit.io
    - PyDeck docs: https://deckgl.readthedocs.io
    - Plotly Express docs: https://plotly.com/python/plotly-express/
"""
 
import csv
from datetime import datetime
from pathlib import Path
 
import pandas as pd
import plotly.express as px
import pydeck as pdk
import streamlit as st
 
# ---------------------------------------------------------------------------
# File paths (relative to this script so the app runs locally AND on the cloud)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
# Original AI version (rewritten - my CSV is next to the script, not in a data/ folder):
# DATA_PATH = BASE_DIR / "data" / "power_plants.csv"
# SAVED_VIEWS_PATH = BASE_DIR / "data" / "saved_views.csv"
# My version:
DATA_PATH = BASE_DIR / "power_plants_6_countries.csv"
SAVED_VIEWS_PATH = BASE_DIR / "saved_views.csv"
SAVED_VIEW_FIELDS = ["saved_at", "page", "countries", "fuels", "min_capacity_mw", "note"]
 
HOURS_PER_YEAR = 8760  # used to convert MW of capacity into maximum possible MWh per year
 
# ---------------------------------------------------------------------------
# Dictionary-driven metadata: one place that controls colors, fuel
# categories and descriptions everywhere in the app (charts, map, legends).
# ---------------------------------------------------------------------------
FUEL_INFO = {
    "Solar":          {"color": "#F2B705", "category": "Renewable",  "desc": "Photovoltaic and solar-thermal farms"},
    "Wind":           {"color": "#4FB3D9", "category": "Renewable",  "desc": "Onshore and offshore wind farms"},
    "Hydro":          {"color": "#1F5FA8", "category": "Renewable",  "desc": "Dams and run-of-river plants"},
    "Biomass":        {"color": "#6A994E", "category": "Renewable",  "desc": "Wood, crop waste and biogas"},
    "Geothermal":     {"color": "#BC4749", "category": "Renewable",  "desc": "Heat from the earth"},
    "Wave and Tidal": {"color": "#2A9D8F", "category": "Renewable",  "desc": "Ocean energy"},
    "Nuclear":        {"color": "#8E44AD", "category": "Low-carbon", "desc": "Fission reactors"},
    "Gas":            {"color": "#E76F51", "category": "Fossil",     "desc": "Natural-gas turbines"},
    "Coal":           {"color": "#3D3D3D", "category": "Fossil",     "desc": "Coal-fired boilers"},
    "Oil":            {"color": "#8C5A3C", "category": "Fossil",     "desc": "Diesel and fuel-oil plants"},
    "Waste":          {"color": "#A8A29E", "category": "Other",      "desc": "Waste-to-energy incinerators"},
    "Storage":        {"color": "#C9A0DC", "category": "Other",      "desc": "Batteries and pumped storage"},
    "Cogeneration":   {"color": "#D4A373", "category": "Other",      "desc": "Combined heat and power"},
    "Other":          {"color": "#CCCCCC", "category": "Other",      "desc": "Unclassified"},
}
CATEGORY_COLORS = {"Renewable": "#2E9E5B", "Low-carbon": "#8E44AD", "Fossil": "#3D3D3D", "Other": "#A8A29E"}
 
# #[DICT_DRIVEN] Known gaps in the dataset, checked against an outside source (Fraunhofer ISE, 2018 figures)
COVERAGE_NOTES = {
    "Germany": ("This dataset lists only ~6.8 GW of solar and ~5.1 GW of wind for Germany, but "
                "Fraunhofer ISE reports ~45.5 GW of solar and ~58.6 GW of wind installed at the end "
                "of 2018. Most small solar and wind installations are missing, so Germany's "
                "renewable share is heavily understated here."),
}
 
# What the user can measure on the Fuel Mix page -> which column / how to aggregate / unit
MIX_METRICS = {
    "Installed capacity": {"column": "capacity_mw", "agg": "sum",   "unit": "MW"},
    "Number of plants":   {"column": "name",        "agg": "count", "unit": "plants"},
}
 
 
# ---------------------------------------------------------------------------
# Data loading and cleaning
# ---------------------------------------------------------------------------
def clean_owner_name(raw_name):
    """#[STR_CLEAN] Standardize one owner name so the same company groups together.
 
    Step 1: missing values become "Unknown owner".
    Step 2: keep only the first owner before a "/", then strip outer spaces
            and collapse repeated inner spaces.
    Step 3: remove trailing punctuation like "." or ",".
    Step 4: only re-case multi-word ALL CAPS or all-lower names, so acronyms
            like "EDF" and "EDF Energy" keep their capitals.
    Step 5: standardize the "Limited"/"Ltd" suffix.
    """
    if pd.isna(raw_name) or str(raw_name).strip() == "":
        return "Unknown owner"
    # Original AI version (rewritten - joint owners like "EDF Energy Renewables/ Infinergy"
    # were treated as a separate company, so their capacity never counted toward the lead owner):
    # name = " ".join(str(raw_name).strip().split())
    # My version: keep only the first owner listed before a "/" (the lead company)
    first_owner = str(raw_name).split("/")[0]
    if first_owner.strip() == "":
        return "Unknown owner"
    name = " ".join(first_owner.strip().split())
    name = name.rstrip(".,;")
    # Original AI version: if name.isupper() or name.islower():
    # My version: leave single-word acronyms like "EDF" alone so they don't become "Edf"
    if (name.isupper() and " " in name) or name.islower():
        name = name.title()
    # Step 5: unify a common suffix so "X Limited" and "X Ltd" group together
    return name.replace(" Limited", " Ltd").replace(" LIMITED", " Ltd").replace(" LTD", " Ltd")
 
 
@st.cache_data
def load_data(path=DATA_PATH):
    """Load the CSV, keep useful columns, and add calculated columns."""
    df = pd.read_csv(path)
 
    # Keep only the columns the app uses (smaller + faster)
    keep = ["country_long", "name", "capacity_mw", "latitude", "longitude",
            "primary_fuel", "commissioning_year", "owner",
            "generation_gwh_2017", "estimated_generation_gwh_2017"]
    df = df[keep].rename(columns={"country_long": "country"})
 
    # Clean text columns
    df["name"] = df["name"].str.strip()
    df["owner_clean"] = df["owner"].apply(clean_owner_name)
 
    # Calculated column 1: fuel category (Renewable / Fossil / ...)
    df["category"] = df["primary_fuel"].map(lambda f: FUEL_INFO.get(f, FUEL_INFO["Other"])["category"])
 
    # Calculated column 2: best available 2017 generation (reported if present, else WRI estimate)
    df["gen_gwh_2017"] = df["generation_gwh_2017"].fillna(df["estimated_generation_gwh_2017"])
 
    # Calculated column 3: capacity factor = actual energy / maximum possible energy
    max_possible_gwh = df["capacity_mw"] * HOURS_PER_YEAR / 1000
    df["capacity_factor"] = df["gen_gwh_2017"] / max_possible_gwh
    # Values above 100% or at/below 0 are data errors - blank them out instead of distorting averages
    # Original AI version (rewritten - it dropped bad plants without telling the user):
    # df.loc[(df["capacity_factor"] <= 0) | (df["capacity_factor"] > 1), "capacity_factor"] = pd.NA
    # My version: flag them first so the Performance page can report how many were dropped
    invalid = (df["capacity_factor"] <= 0) | (df["capacity_factor"] > 1)
    df["cf_invalid"] = invalid            # remember which plants were dropped so the app can report it
    df.loc[invalid, "capacity_factor"] = pd.NA
 
    # Map colors as [R, G, B] lists for PyDeck
    df["rgb"] = df["primary_fuel"].map(lambda f: hex_to_rgb(FUEL_INFO.get(f, FUEL_INFO["Other"])["color"]))
    return df
 
 
def hex_to_rgb(hex_color):
    """Convert '#RRGGBB' into [R, G, B] for PyDeck."""
    hex_color = hex_color.lstrip("#")
    return [int(hex_color[i:i + 2], 16) for i in (0, 2, 4)]
 
 
# ---------------------------------------------------------------------------
# [FUNC] Reusable chart + helper functions
# ---------------------------------------------------------------------------
def make_bar_chart(data, x, y, title, x_label, y_label, color=None,
                   color_map=None, horizontal=False, barmode="stack", height=450):
    """[FUNC] Build a styled Plotly bar chart. Used on the Fuel Mix,
    Performance and Owners pages. Default parameters: color_map, horizontal,
    barmode and height."""
    if color_map is None:
        color_map = {fuel: info["color"] for fuel, info in FUEL_INFO.items()}
    fig = px.bar(
        data,
        x=y if horizontal else x,
        y=x if horizontal else y,
        color=color,
        color_discrete_map=color_map,
        orientation="h" if horizontal else "v",
        barmode=barmode,
        title=title,
        labels={x: x_label, y: y_label},
        height=height,
    )
    fig.update_layout(
        template="plotly_white",
        title_font_size=18,
        legend_title_text=color.replace("_", " ").title() if color else None,
        margin=dict(l=10, r=10, t=60, b=10),
    )
    if horizontal:
        fig.update_yaxes(categoryorder="total ascending")
    return fig
 
 
def filter_plants(df, countries=None, fuels=None, min_capacity=0.0):
    """Compound filter: country IN list AND fuel IN list AND capacity >= minimum.
    Any argument left as None means 'no filter on this column'."""
    mask = df["capacity_mw"] >= min_capacity
    if countries:
        mask &= df["country"].isin(countries)
    if fuels:
        mask &= df["primary_fuel"].isin(fuels)
    return df[mask]
 
 
def show_empty_warning(what="plants"):
    """One consistent, friendly message whenever filters return nothing."""
    st.warning(f"No {what} match these filters. Try selecting more countries or fuels, "
               "or lowering the minimum capacity.")
 
 
def parse_min_capacity(text, default=0.0):
    """#[INPUT_CHECK] Turn a user's typed text into a valid capacity (MW).
 
    Returns (value, error_message). error_message is None if input was fine.
    """
    if text is None or text.strip() == "":
        return default, None                       # blank means "no minimum"
    try:
        # Original AI version (augmented - "50 MW" was rejected even though it's a sensible input):
        # value = float(text.replace(",", ""))       # allow "1,000"
        # My version: also accept a trailing "MW" in any case, e.g. "50 MW" or "50mw"
        cleaned = text.replace(",", "").strip().lower().removesuffix("mw").strip()
        value = float(cleaned)
    except ValueError:
        return default, f"'{text}' is not a number - showing all plants instead."
    if value < 0:
        return default, "Capacity can't be negative - showing all plants instead."
    if value > 10000:
        return default, "No plant in this dataset is larger than ~8,500 MW - showing all plants instead."
    return value, None
 
 
# ---------------------------------------------------------------------------
# [FILE] Saved views: read/write a small CSV file
# ---------------------------------------------------------------------------
def save_view(page, countries, fuels, min_capacity, note=""):
    """Append one row describing the current view to saved_views.csv."""
    is_new_file = not SAVED_VIEWS_PATH.exists()
    with open(SAVED_VIEWS_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SAVED_VIEW_FIELDS)
        if is_new_file:
            writer.writeheader()
        writer.writerow({
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "page": page,
            "countries": "; ".join(countries) if countries else "All",
            "fuels": "; ".join(fuels) if fuels else "All",
            "min_capacity_mw": min_capacity,
            "note": note.strip(),
        })
 
 
def read_saved_views():
    """Read saved_views.csv into a list of dictionaries (empty list if none yet)."""
    if not SAVED_VIEWS_PATH.exists():
        return []
    try:
        with open(SAVED_VIEWS_PATH, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error):
        st.error("The saved-views file couldn't be read. It may be corrupted; try clearing it.")
        return []
 
 
def save_view_widget(page, countries, fuels, min_capacity):
    """Small reusable 'save this view' form placed at the bottom of each analysis page."""
    with st.expander("💾 Save this view"):
        note = st.text_input("Optional note", key=f"note_{page}", placeholder="e.g. Brazil hydro for memo")
        if st.button("Save view", key=f"save_{page}"):
            save_view(page, countries, fuels, min_capacity, note)
            st.success("Saved! Find it on the Saved Views page.")
 
 
# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def page_overview(df):
    st.title("⚡ Grid Check: How Six Countries Make Their Electricity")
    st.markdown(
        """
        **Who this is for:** an energy-policy analyst comparing how quickly countries are
        moving from fossil fuels to clean power.
 
        **The story in four steps** (use the sidebar to move through them):
        1. **Fuel Mix** – what each country has built, and how renewable it is.
        2. **Plant Map** – where those plants are, and which ones dominate.
        3. **Performance** – capacity isn't output: which fuels actually deliver energy?
        4. **Owners** – who controls the capacity.
 
        *Capacity (MW)* is the maximum a plant can produce at once. *Generation (GWh)* is the
        energy it actually produced over a year.
        """
    )
 
    # [LISTDICT] Build one summary record per country, then loop over them to draw cards
    country_summaries = []
    for country in sorted(df["country"].unique()):
        sub = df[df["country"] == country]
        total_mw = sub["capacity_mw"].sum()
        renewable_mw = sub.loc[sub["category"] == "Renewable", "capacity_mw"].sum()
        country_summaries.append({
            "country": country,
            "plants": len(sub),
            "total_gw": total_mw / 1000,
            "renewable_pct": 100 * renewable_mw / total_mw if total_mw else 0,
            "top_fuel": sub.groupby("primary_fuel")["capacity_mw"].sum().idxmax(),
        })
 
    st.subheader("Country snapshot")
    cols = st.columns(3)
    for i, summary in enumerate(country_summaries):
        with cols[i % 3]:
            st.metric(
                label=f"{summary['country']} · {summary['plants']:,} plants",
                value=f"{summary['total_gw']:,.1f} GW",
                delta=f"{summary['renewable_pct']:.0f}% renewable",
                delta_color="off",
            )
            st.caption(f"Largest fuel by capacity: **{summary['top_fuel']}**")
            if summary["country"] in COVERAGE_NOTES:
                st.caption("⚠️ Incomplete data: see note below")
 
    # Show a warning for any country with a known coverage gap
    for country, note in COVERAGE_NOTES.items():
        st.warning(f"**{country}:** {note}")
 
    with st.expander("Fuel types in this dataset"):
        st.dataframe(
            pd.DataFrame([{"Fuel": f, "Category": i["category"], "Description": i["desc"]}
                          for f, i in FUEL_INFO.items()]),
            hide_index=True, width="stretch",
        )
    st.info("Data note: the database covers plants of roughly 1 MW and up as of ~2018-2019, "
            "so very small rooftop solar is not included.")
 
 
def page_fuel_mix(df):
    st.title("1 · Fuel Mix: What has each country built?")
    st.markdown("Pick countries and a measure. **Percentage view** makes countries of very "
                "different sizes comparable – India's grid is far larger than France's.")
 
    all_countries = sorted(df["country"].unique())
    c1, c2, c3 = st.columns([2, 1, 1])
    countries = c1.multiselect("Countries", all_countries, default=all_countries)
    metric_name = c2.radio("Measure", list(MIX_METRICS.keys()))
    as_percent = c3.toggle("Show as % of country total", value=True)
 
    if not countries:
        show_empty_warning("countries")
        return
 
    metric = MIX_METRICS[metric_name]
    subset = filter_plants(df, countries=countries)
 
    # Aggregate: groupby country + fuel, then convert to percent of each country's total
    mix = (subset.groupby(["country", "primary_fuel"])[metric["column"]]
                 .agg(metric["agg"]).reset_index(name="value"))
    if as_percent:
        mix["value"] = 100 * mix["value"] / mix.groupby("country")["value"].transform("sum")
        y_label = f"Share of {metric_name.lower()} (%)"
    else:
        y_label = f"{metric_name} ({metric['unit']})"
 
    fig = make_bar_chart(mix, x="country", y="value", color="primary_fuel",
                         title=f"{metric_name} by fuel and country",
                         x_label="Country", y_label=y_label)
    st.plotly_chart(fig, width="stretch")
 
    # Renewable vs fossil summary pivot table
    st.subheader("Renewable vs. fossil share of capacity")
    pivot = pd.pivot_table(subset, values="capacity_mw", index="country",
                           columns="category", aggfunc="sum", fill_value=0)
    pivot_pct = (pivot.div(pivot.sum(axis=1), axis=0) * 100).round(1)
    pivot_pct = pivot_pct.sort_values("Renewable", ascending=False) if "Renewable" in pivot_pct else pivot_pct
    st.dataframe(pivot_pct.style.format("{:.1f}%"), width="stretch")
    if "Renewable" in pivot_pct:
        leader = pivot_pct["Renewable"].idxmax()
        st.markdown(f"**Takeaway:** among the selected countries, **{leader}** has the highest "
                    f"renewable share of capacity ({pivot_pct.loc[leader, 'Renewable']:.1f}%).")
 
    # #[LOOP_VS_PANDAS] Verify the groupby with a hand-written loop
    with st.expander("🔍 Check the math: loop vs. Pandas"):
        check_country = st.selectbox("Country to verify", countries)
        rows = df[df["country"] == check_country]
 
        # Loop + dictionary version
        # Original AI version (augmented - it only checked MW totals, not plant counts):
        # loop_totals = {}
        # for fuel, mw in zip(rows["primary_fuel"], rows["capacity_mw"]):
        #     loop_totals[fuel] = loop_totals.get(fuel, 0) + mw
        # My version: count plants per fuel in the same loop
        loop_totals = {}
        loop_counts = {}
        for fuel, mw in zip(rows["primary_fuel"], rows["capacity_mw"]):
            loop_totals[fuel] = loop_totals.get(fuel, 0) + mw
            loop_counts[fuel] = loop_counts.get(fuel, 0) + 1
 
        # Pandas version
        pandas_totals = rows.groupby("primary_fuel")["capacity_mw"].sum().to_dict()
 
        # Original AI version (augmented - compared MW totals only):
        # compare = pd.DataFrame({"Loop (MW)": pd.Series(loop_totals),
        #                         "Pandas (MW)": pd.Series(pandas_totals)}).round(2)
        # compare["Match?"] = (compare["Loop (MW)"] - compare["Pandas (MW)"]).abs() < 0.01
        # My version: also compare plant counts against value_counts()
        pandas_counts = rows["primary_fuel"].value_counts().to_dict()
        compare = pd.DataFrame({"Loop (MW)": pd.Series(loop_totals),
                                "Pandas (MW)": pd.Series(pandas_totals),
                                "Loop (plants)": pd.Series(loop_counts),
                                "Pandas (plants)": pd.Series(pandas_counts)}).round(2)
        compare["Match?"] = (((compare["Loop (MW)"] - compare["Pandas (MW)"]).abs() < 0.01)
                             & (compare["Loop (plants)"] == compare["Pandas (plants)"]))
        st.dataframe(compare, width="stretch")
        if compare["Match?"].all():
            st.success("Both methods give identical totals for every fuel.")
        else:
            st.error("Mismatch found – check the data for missing values.")
 
    # Repeat the coverage warning for any selected country with a known gap
    for country in countries:
        if country in COVERAGE_NOTES:
            st.warning(f"**{country}:** {COVERAGE_NOTES[country]}")
 
    save_view_widget("Fuel Mix", countries, None, 0)
 
 
def page_map(df):
    st.title("2 · Plant Map: Where are the plants?")
    st.markdown("Each dot is a plant, sized by capacity and colored by fuel. Hover for details. "
                "Switch to **heatmap** to see where capacity is concentrated.")
 
    all_countries = sorted(df["country"].unique())
    c1, c2 = st.columns(2)
    country = c1.selectbox("Country", all_countries, index=all_countries.index("India"))
    # [LISTCOMP] Only offer fuels that actually exist in the chosen country
    country_fuels = sorted({f for f in df.loc[df["country"] == country, "primary_fuel"]})
    fuel_labels = [f"{f} ({FUEL_INFO.get(f, FUEL_INFO['Other'])['category']})" for f in country_fuels]
    chosen_labels = c2.multiselect("Fuels", fuel_labels, default=fuel_labels)
    fuels = [label.split(" (")[0] for label in chosen_labels]
 
    c3, c4 = st.columns([3, 1])
    max_cap = float(df.loc[df["country"] == country, "capacity_mw"].max())
    min_capacity = c3.slider("Minimum plant capacity (MW)", 0.0, min(max_cap, 2000.0), 0.0, step=5.0)
    layer_type = c4.radio("Map style", ["Plants", "Heatmap"], key="map_style")
 
    if not fuels:
        show_empty_warning("fuels")
        return
    plants = filter_plants(df, countries=[country], fuels=fuels, min_capacity=min_capacity)
    if plants.empty:
        show_empty_warning()
        return
 
    map_data = plants[["name", "primary_fuel", "capacity_mw", "owner_clean",
                       "latitude", "longitude", "rgb"]].copy()
    map_data["radius"] = map_data["capacity_mw"].clip(lower=1) ** 0.5 * 600  # area ~ capacity
 
    if layer_type == "Plants":
        layer = pdk.Layer(
            "ScatterplotLayer", data=map_data,
            get_position=["longitude", "latitude"], get_fill_color="rgb",
            get_radius="radius", radius_min_pixels=2, radius_max_pixels=40,
            opacity=0.75, stroked=True, get_line_color=[255, 255, 255],
            line_width_min_pixels=0.5, pickable=True,
        )
    else:
        layer = pdk.Layer(
            "HeatmapLayer", data=map_data,
            get_position=["longitude", "latitude"], get_weight="capacity_mw",
            radius_pixels=40, pickable=False,
        )
 
    view = pdk.ViewState(latitude=map_data["latitude"].mean(),
                         longitude=map_data["longitude"].mean(), zoom=3.5, pitch=0)
    tooltip = {"html": "<b>{name}</b><br/>Fuel: {primary_fuel}<br/>"
                       "Capacity: {capacity_mw} MW<br/>Owner: {owner_clean}",
               "style": {"backgroundColor": "#1f2937", "color": "white"}}
    st.pydeck_chart(pdk.Deck(layers=[layer], initial_view_state=view,
                             map_style="light", tooltip=tooltip if layer_type == "Plants" else None))
 
    # Legend (built from the same color dictionary as the map)
    legend = " ".join(f"<span style='color:{FUEL_INFO.get(f, FUEL_INFO['Other'])['color']}'>●</span> {f}"
                      for f in fuels)
    st.markdown(legend, unsafe_allow_html=True)
 
    st.subheader(f"Top 10 largest plants shown ({len(plants):,} plants, "
                 f"{plants['capacity_mw'].sum() / 1000:,.1f} GW total)")
    top10 = plants.nlargest(10, "capacity_mw")[["name", "primary_fuel", "capacity_mw", "owner_clean"]]
    top10.columns = ["Plant", "Fuel", "Capacity (MW)", "Owner"]
    st.dataframe(top10, hide_index=True, width="stretch")
 
    # #[MANUAL_CALC] Manual max / min / average loop compared with Pandas
    with st.expander("🔍 Check the math: manual max, min and average"):
        # Original AI version (augmented - the loop found the max value but not which plant it was):
        # largest, smallest, running_total, count = None, None, 0.0, 0
        # for mw in plants["capacity_mw"]:
        #     if largest is None or mw > largest:
        #         largest = mw
        # My version: also remember the name of the largest plant
        largest, smallest, running_total, count = None, None, 0.0, 0
        largest_plant_name = None
        for plant_name, mw in zip(plants["name"], plants["capacity_mw"]):
            if largest is None or mw > largest:
                largest = mw
                largest_plant_name = plant_name
            if smallest is None or mw < smallest:
                smallest = mw
            running_total += mw
            count += 1
        manual_avg = running_total / count
        st.write(pd.DataFrame({
            "Statistic": ["Max (MW)", "Min (MW)", "Average (MW)"],
            "Loop": [largest, smallest, round(manual_avg, 3)],
            "Pandas": [plants["capacity_mw"].max(), plants["capacity_mw"].min(),
                       round(plants["capacity_mw"].mean(), 3)],
        }))
        if (largest == plants["capacity_mw"].max() and smallest == plants["capacity_mw"].min()
                and abs(manual_avg - plants["capacity_mw"].mean()) < 1e-9):
            st.success("Loop results match .max(), .min() and .mean().")
        st.caption(f"Largest plant found by the loop: {largest_plant_name} ({largest:,.0f} MW)")
 
    save_view_widget("Plant Map", [country], fuels, min_capacity)
 
 
def page_performance(df):
    st.title("3 · Performance: Which fuels actually deliver?")
    st.markdown(
        """
        A 100 MW solar farm and a 100 MW nuclear plant have the same *capacity*, but the nuclear
        plant produces far more energy because it runs day and night.
        **Capacity factor** = energy produced in 2017 ÷ energy it could produce running flat out
        all year. Higher means the plant delivers more of what it's rated for.
        """
    )
    all_countries = sorted(df["country"].unique())
    c1, c2 = st.columns([2, 1])
    countries = c1.multiselect("Countries", all_countries, default=["France", "Germany", "India"])
    # Original AI version (rewritten - a default of 10 MW hid most small solar farms):
    # min_text = c2.text_input("Only plants at least this big (MW)", value="10",
    #                          help="Type a number. Leave blank for all plants.")
    # My version: default is 0 so small solar farms aren't hidden before the user chooses a filter
    min_text = c2.text_input("Only plants at least this big (MW)", value="0",
                             help="Type a number. 0 or blank shows all plants.")
 
    min_capacity, error = parse_min_capacity(min_text)
    if error:
        st.error(error)
 
    if not countries:
        show_empty_warning("countries")
        return
 
    plants = filter_plants(df, countries=countries, min_capacity=min_capacity)
    dropped = int(plants["cf_invalid"].sum())   # count bad-data plants before removing them
    plants = plants.dropna(subset=["capacity_factor"])
    if plants.empty:
        show_empty_warning("plants with generation data")
        return
 
    # Capacity-weighted average capacity factor per fuel per country
    plants = plants.assign(gen_x=plants["gen_gwh_2017"],
                           max_x=plants["capacity_mw"] * HOURS_PER_YEAR / 1000)
    perf = (plants.groupby(["primary_fuel", "country"])[["gen_x", "max_x"]].sum()
                  .assign(cf_pct=lambda t: 100 * t["gen_x"] / t["max_x"]).reset_index())
    # Ignore fuel/country pairs with tiny samples
    counts = plants.groupby(["primary_fuel", "country"]).size().rename("n").reset_index()
    perf = perf.merge(counts, on=["primary_fuel", "country"])
    perf = perf[perf["n"] >= 3].sort_values("cf_pct", ascending=False)
 
    if perf.empty:
        show_empty_warning("fuel groups with at least 3 plants")
        return
 
    country_colors = dict(zip(all_countries, px.colors.qualitative.Safe))
    fig = make_bar_chart(perf, x="primary_fuel", y="cf_pct", color="country",
                         color_map=country_colors, barmode="group",
                         title="Capacity factor by fuel (capacity-weighted, 2017)",
                         x_label="Primary fuel", y_label="Capacity factor (%)")
    fig.update_yaxes(range=[0, 100], ticksuffix="%")
    st.plotly_chart(fig, width="stretch")
 
    best = perf.iloc[0]
    # Original AI version (rewritten - the "below 30%" claim was hard-coded and is
    # false for Brazil, where solar + wind average ~39%):
    # st.markdown(f"**Takeaway:** {best['primary_fuel']} in {best['country']} has the highest "
    #             f"capacity factor here (~{best['cf_pct']:.0f}%). Solar and wind typically land "
    #             f"well below 30%, which is why a country needs much more renewable *capacity* "
    #             f"to replace the same fossil *energy*.")
    # My version: compute the solar/wind and fossil numbers from the current selection
    takeaway = (f"**Takeaway:** {best['primary_fuel']} in {best['country']} has the highest "
                f"capacity factor here (~{best['cf_pct']:.0f}%).")
    variable = perf[perf["primary_fuel"].isin(["Solar", "Wind"])]
    fossil = perf[perf["primary_fuel"].isin(["Coal", "Gas", "Oil"])]
    if not variable.empty:
        variable_cf = 100 * variable["gen_x"].sum() / variable["max_x"].sum()
        takeaway += f" Solar and wind together average ~{variable_cf:.0f}%"
        if not fossil.empty:
            fossil_cf = 100 * fossil["gen_x"].sum() / fossil["max_x"].sum()
            takeaway += f", vs. ~{fossil_cf:.0f}% for coal, gas and oil"
            # Only make the "need more capacity" point when the data supports it
            if variable_cf < fossil_cf:
                takeaway += (", so the selected countries need more renewable *capacity* "
                             "to replace the same fossil *energy*")
        takeaway += "."
    st.markdown(takeaway)
 
    # Second chart: capacity share vs generation share for the selected countries
    st.subheader("Share of capacity vs. share of energy")
    share = plants.groupby("category")[["capacity_mw", "gen_gwh_2017"]].sum()
    share = (share / share.sum() * 100).reset_index().melt(
        id_vars="category", var_name="measure", value_name="pct")
    share["measure"] = share["measure"].map({"capacity_mw": "Capacity (MW)",
                                             "gen_gwh_2017": "Generation (GWh)"})
    fig2 = px.bar(share, x="measure", y="pct", color="category", color_discrete_map=CATEGORY_COLORS,
                  title="Capacity share vs. generation share by fuel category",
                  labels={"measure": "", "pct": "Share of total (%)", "category": "Category"},
                  text=share["pct"].round(0).astype(int).astype(str) + "%", height=420)
    fig2.update_layout(template="plotly_white", title_font_size=18)
    st.plotly_chart(fig2, width="stretch")
 
    st.caption("Generation for most plants is a WRI model estimate, not metered output, "
               "so treat small differences with caution. Groups with fewer than 3 plants are hidden.")
    if dropped:
        plant_word = "plant was" if dropped == 1 else "plants were"
        st.caption(f"{dropped:,} {plant_word} excluded because their generation data implied a "
                   "capacity factor above 100% or at/below 0%, which isn't physically possible.")
    save_view_widget("Performance", countries, None, min_capacity)
 
 
def page_owners(df):
    st.title("4 · Owners: Who controls the capacity?")
    st.markdown("Owner names in the raw data are messy (extra spaces, ALL CAPS, inconsistent "
                "suffixes). They are cleaned before grouping so the same company counts once.")
 
    all_countries = sorted(df["country"].unique())
    c1, c2, c3 = st.columns([1, 1, 1])
    country = c1.selectbox("Country", all_countries, index=all_countries.index("United Kingdom"))
    top_n = c2.number_input("How many owners to show", min_value=3, max_value=30, value=10, step=1)
    category = c3.selectbox("Fuel category", ["All"] + list(CATEGORY_COLORS.keys()))
 
    plants = filter_plants(df, countries=[country])
    if category != "All":
        plants = plants[plants["category"] == category]
    known = plants[plants["owner_clean"] != "Unknown owner"]
 
    unknown_share = 1 - len(known) / len(plants) if len(plants) else 1
    if known.empty:
        label = "plants" if category == "All" else f"{category.lower()} plants"
        st.warning(f"No owner information is recorded for {label} in {country}. Try another country.")
        return
    if unknown_share > 0.5:
        st.info(f"Heads up: {unknown_share:.0%} of these plants have no owner listed, "
                "so this ranking covers only part of the fleet.")
 
    owners = (known.groupby(["owner_clean", "category"])["capacity_mw"].sum().reset_index())
    top_owner_names = (owners.groupby("owner_clean")["capacity_mw"].sum()
                             .nlargest(int(top_n)).index)
    owners = owners[owners["owner_clean"].isin(top_owner_names)]
 
    fig = make_bar_chart(owners, x="owner_clean", y="capacity_mw", color="category",
                         color_map=CATEGORY_COLORS, horizontal=True,
                         title=f"Top {int(top_n)} owners by capacity in {country}",
                         x_label="Owner", y_label="Capacity (MW)", height=120 + 32 * int(top_n))
    st.plotly_chart(fig, width="stretch")
 
    # Search box
    query = st.text_input("Search for an owner", placeholder="e.g. EDF, Statkraft, NTPC")
    if query.strip():
        matches = known[known["owner_clean"].str.lower().str.contains(query.strip().lower(), regex=False)]
        if matches.empty:
            st.warning(f"No owners matching '{query}' in {country}.")
        else:
            summary = (matches.groupby("owner_clean")
                              .agg(plants=("name", "count"), capacity_mw=("capacity_mw", "sum"))
                              .sort_values("capacity_mw", ascending=False))
            st.dataframe(summary, width="stretch")
 
    with st.expander("See how owner names were cleaned"):
        examples = df.loc[df["owner"].notna() & (df["owner"] != df["owner_clean"]),
                          ["owner", "owner_clean"]].drop_duplicates().head(10)
        examples.columns = ["Raw name", "Cleaned name"]
        st.dataframe(examples, hide_index=True, width="stretch")
 
    save_view_widget("Owners", [country], None, 0)
 
 
def page_saved(df):
    st.title("💾 Saved Views")
    views = read_saved_views()
    if not views:
        st.info("Nothing saved yet. Use the **Save this view** box at the bottom of any analysis page.")
        return
 
    # Loop over the list of dictionaries to display each saved view
    for i, view in enumerate(reversed(views), start=1):
        with st.container(border=True):
            st.markdown(f"**{i}. {view['page']}** · saved {view['saved_at']}")
            st.caption(f"Countries: {view['countries']} | Fuels: {view['fuels']} | "
                       f"Min capacity: {view['min_capacity_mw']} MW")
            if view.get("note"):
                st.write(f"📝 {view['note']}")
 
    st.download_button("Download saved views (CSV)", SAVED_VIEWS_PATH.read_bytes(),
                       file_name="saved_views.csv", mime="text/csv")
    if st.button("Clear all saved views"):
        SAVED_VIEWS_PATH.unlink(missing_ok=True)
        st.rerun()
    st.caption("On Streamlit Community Cloud this file resets when the app restarts.")
 
 
# Page routing: sidebar label -> function that draws the page
PAGES = {
    "🏠 Overview": page_overview,
    "1 · Fuel Mix": page_fuel_mix,
    "2 · Plant Map": page_map,
    "3 · Performance": page_performance,
    "4 · Owners": page_owners,
    "💾 Saved Views": page_saved,
}
 
 
def main():
    st.set_page_config(page_title="Grid Check", page_icon="⚡", layout="wide")
    try:
        df = load_data()
    except FileNotFoundError:
        st.error(f"Data file not found at `{DATA_PATH.relative_to(BASE_DIR)}`. "
                 "Make sure the CSV is in the same folder as project.py.")
        st.stop()
 
    st.sidebar.title("⚡ Grid Check")
    choice = st.sidebar.radio("Go to", list(PAGES.keys()))
    st.sidebar.markdown("---")
    st.sidebar.caption(f"{len(df):,} power plants · {df['country'].nunique()} countries\n\n"
                       "Source: WRI Global Power Plant Database")
    PAGES[choice](df)
 
 
if __name__ == "__main__":
    main()
 