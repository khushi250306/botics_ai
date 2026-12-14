"""Business logic. Plain Python/pandas only: no Streamlit, no AI.
All numbers come from here, never from the AI model."""
import pandas as pd


def load_data(data_dir):
    components = pd.read_csv(f"{data_dir}/components.csv")
    bom = pd.read_csv(f"{data_dir}/bom.csv")
    suppliers = pd.read_csv(f"{data_dir}/suppliers.csv")
    return components, bom, suppliers


def _bom_with_stock(components, bom, product_id):
    b = bom[bom["product_id"] == product_id]
    return b.merge(components, on="component_id", how="left")


def calculate_shortage(components, bom, product_id, quantity):
    df = _bom_with_stock(components, bom, product_id)
    df["required"] = df["qty_per_unit"] * quantity
    df["shortage"] = (df["required"] - df["stock"]).clip(lower=0)
    df["shortage_cost"] = df["shortage"] * df["unit_price"]
    return df[["component_id", "component_name", "qty_per_unit", "required",
               "stock", "shortage", "unit_price", "shortage_cost"]]


def max_kits_possible(components, bom, product_id):
    df = _bom_with_stock(components, bom, product_id)
    return int((df["stock"] // df["qty_per_unit"]).min())


def material_cost_per_unit(components, bom, product_id):
    df = _bom_with_stock(components, bom, product_id)
    return float((df["qty_per_unit"] * df["unit_price"]).sum())


def suppliers_for(shortage_df, suppliers):
    """Map each short component to the suppliers that can provide it."""
    short_ids = set(shortage_df.loc[shortage_df["shortage"] > 0, "component_id"])
    rows = []
    for _, s in suppliers.iterrows():
        covered = short_ids & set(s["components_supplied"].split(";"))
        if covered:
            rows.append({"supplier": s["supplier_name"], "email": s["email"],
                         "covers": len(covered), "of": len(short_ids)})
    return pd.DataFrame(rows).sort_values("covers", ascending=False) if rows else pd.DataFrame()


def compare_quotes(quotes):
    """Score quotes: price 40%, quality 30%, delivery 20%, payment terms 10%."""
    q = quotes.copy()
    q["total"] = q["unit_price"] * q["quantity"] + q["shipping"]
    price = q["total"].min() / q["total"]
    delivery = q["delivery_days"].min() / q["delivery_days"]
    quality = q["quality_pct"] / 100
    payment = q["payment_terms"].astype(str).str.lower().apply(
        lambda t: 0.5 if "advance" in t else 1.0)
    q["score"] = (0.4 * price + 0.3 * quality + 0.2 * delivery + 0.1 * payment).round(3)
    return q.sort_values("score", ascending=False).reset_index(drop=True)
