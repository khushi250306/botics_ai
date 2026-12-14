"""Import EasyEDA/JLC-style BOM exports and flag data-quality problems."""
import io, re
import pandas as pd

MISSING = {"", "nan", "none", "null", "undefined", "module"}
VAL = re.compile(r"(\d+(?:\.\d+)?)\s*(uf|nf|pf)", re.I)  # capacitor values only


def _blank(v):
    return str(v).strip().lower() in MISSING


def load_bom(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16")
    else:
        text = data.decode("utf-8-sig")
    head = text.splitlines()[0]
    sep = "\t" if "\t" in head else (";" if ";" in head else ",")
    df = pd.read_csv(io.StringIO(text), sep=sep)
    df.columns = [c.strip() for c in df.columns]
    df["Quantity"] = pd.to_numeric(df["Quantity"], errors="coerce").fillna(0).astype(int)
    return df


def flag_issues(df):
    flags = []
    for _, r in df.iterrows():
        f, mpn = [], r["Manufacturer Part"]
        n_des = len([d for d in re.split(r"[,\s]+", str(r["Designator"]).strip('"')) if d])
        if n_des != r["Quantity"]:
            f.append(f"qty {r['Quantity']} but {n_des} designators")
        if _blank(mpn):
            f.append("no manufacturer part")
        if _blank(r["Supplier Part"]):
            f.append("no supplier part no.")
        if pd.isna(r["Price"]):
            f.append("no price")
        a, b = VAL.search(str(r["Name"])), VAL.search(str(mpn))
        if a and b and a.group(0).replace(" ", "").lower() != b.group(0).replace(" ", "").lower():
            f.append(f"value '{a.group(0)}' differs from part '{mpn}'")
        if re.fullmatch(r"[A-Z]{1,4}\d+", str(r["Name"])):
            f.append("name looks like a reference, not a part")
        flags.append("; ".join(f))
    out = df.copy()
    out["Issues"] = flags
    return out
