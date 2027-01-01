import csv
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

# Fixed seed so every run produces the exact same reproducible chaos
random.seed(42)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
INTERNAL_CSV = DATA_DIR / "internal_ledger.csv"
EXTERNAL_CSV = DATA_DIR / "external_bank.csv"

CSV_HEADERS = [
    "external_id",
    "reference_id",
    "amount",
    "fee",
    "currency",
    "direction",
    "status",
    "transaction_date",
    "description",
]

# Standard gateway fee: 2.9% + $0.30 (classic Stripe-style pricing)
STANDARD_FEE_RATE = Decimal("0.029")
STANDARD_FIXED_FEE = Decimal("0.30")


def calculate_fee(amount: Decimal, rate: Decimal = STANDARD_FEE_RATE) -> Decimal:
    """Deterministic Decimal fee calculation (no floating-point drift)."""
    fee = (amount * rate) + STANDARD_FIXED_FEE
    return fee.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def random_amount() -> Decimal:
    """Generate a realistic transaction amount between $25.00 and $1,500.00."""
    cents = random.randint(2500, 150000)
    return (Decimal(cents) / Decimal("100")).quantize(Decimal("0.01"))


def format_ts(dt: datetime) -> str:
    """Format a timezone-aware datetime as ISO-8601 UTC."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_row(
    external_id: str,
    reference_id: str,
    amount: Decimal,
    fee: Decimal,
    tx_date: datetime,
    direction: str = "CREDIT",
    status: str = "SETTLED",
    description: str = "",
) -> dict:
    return {
        "external_id": external_id,
        "reference_id": reference_id,
        "amount": f"{amount:.2f}",
        "fee": f"{fee:.2f}",
        "currency": "USD",
        "direction": direction,
        "status": status,
        "transaction_date": format_ts(tx_date),
        "description": description,
    }

def generate_datasets() -> tuple[list[dict], list[dict]]:
    internal_rows: list[dict] = []
    external_rows: list[dict] = []

    base_time = datetime(2027, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
    tx_counter = 1

    def next_ids() -> tuple[str, str, str]:
        nonlocal tx_counter
        idx = tx_counter
        tx_counter += 1
        return f"INT-{idx:05d}", f"BNK-{idx:05d}", f"ORD-2027-{idx:04d}"

    # 1. Clean Matches (38 transactions)
    for i in range(38):
        int_id, bnk_id, ref_id = next_ids()
        amt = random_amount()
        fee = calculate_fee(amt)
        tx_date = base_time + timedelta(hours=i * 2)

        internal_rows.append(
            make_row(int_id, ref_id, amt, fee, tx_date, description="Standard checkout payment")
        )
        external_rows.append(
            make_row(bnk_id, ref_id, amt, fee, tx_date, description="Gateway settlement")
        )

    # 2. MISSING_IN_BANK (3 transactions: in internal ledger, absent from bank CSV)
    for i in range(3):
        int_id, _, ref_id = next_ids()
        amt = random_amount()
        fee = calculate_fee(amt)
        tx_date = base_time + timedelta(days=1, hours=i * 3)

        internal_rows.append(
            make_row(int_id, ref_id, amt, fee, tx_date, description="Customer payout — missing bank settlement")
        )

    # 3. MISSING_IN_INTERNAL (2 transactions: unexpected bank charges/credits not in our ledger)
    for i in range(2):
        _, bnk_id, ref_id = next_ids()
        amt = random_amount()
        fee = Decimal("0.00")
        tx_date = base_time + timedelta(days=2, hours=i * 4)

        external_rows.append(
            make_row(
                bnk_id,
                f"UNEXPECTED-{ref_id}",
                amt,
                fee,
                tx_date,
                direction="DEBIT",
                description="Unrecorded bank adjustment / wire fee",
            )
        )

    # 4. AMOUNT_MISMATCH (2 transactions: bank settled a different dollar amount)
    for i in range(2):
        int_id, bnk_id, ref_id = next_ids()
        amt = random_amount()
        bank_amt = amt - Decimal("15.00") if i == 0 else amt + Decimal("42.50")
        fee = calculate_fee(amt)
        tx_date = base_time + timedelta(days=3, hours=i * 2)

        internal_rows.append(
            make_row(int_id, ref_id, amt, fee, tx_date, description="Order capture")
        )
        external_rows.append(
            make_row(bnk_id, ref_id, bank_amt, fee, tx_date, description="Gateway settlement (amount mismatch)")
        )

    # 5. FEE_VARIANCE (2 transactions: same gross amount, but gateway charged 3.9% instead of 2.9%)
    for i in range(2):
        int_id, bnk_id, ref_id = next_ids()
        amt = random_amount()
        expected_fee = calculate_fee(amt, rate=STANDARD_FEE_RATE)
        inflated_fee = calculate_fee(amt, rate=Decimal("0.039"))
        tx_date = base_time + timedelta(days=4, hours=i * 2)

        internal_rows.append(
            make_row(int_id, ref_id, amt, expected_fee, tx_date, description="Order capture (2.9% expected fee)")
        )
        external_rows.append(
            make_row(bnk_id, ref_id, amt, inflated_fee, tx_date, description="Gateway settlement (international/premium fee drift)")
        )

    # 6. DUPLICATE_CHARGE (1 internal order, 2 separate settled rows in bank CSV)
    int_id, bnk_id, ref_id = next_ids()
    amt = Decimal("499.00")
    fee = calculate_fee(amt)
    tx_date = base_time + timedelta(days=5)

    internal_rows.append(
        make_row(int_id, ref_id, amt, fee, tx_date, description="Single customer order")
    )
    external_rows.append(
        make_row(bnk_id, ref_id, amt, fee, tx_date, description="Gateway settlement #1")
    )
    external_rows.append(
        make_row(f"{bnk_id}-DUP", ref_id, amt, fee, tx_date + timedelta(minutes=2), description="Gateway settlement #2 (duplicate charge)")
    )

    # 7. TIMING_LAG (2 transactions: exact amount/fee match, but bank settled 3 days later)
    for i in range(2):
        int_id, bnk_id, ref_id = next_ids()
        amt = random_amount()
        fee = calculate_fee(amt)
        internal_date = base_time + timedelta(days=6, hours=i * 2)
        bank_date = internal_date + timedelta(days=3)

        internal_rows.append(
            make_row(int_id, ref_id, amt, fee, internal_date, description="Order authorized Friday")
        )
        external_rows.append(
            make_row(bnk_id, ref_id, amt, fee, bank_date, description="Gateway settlement (T+3 lag)")
        )

    # Shuffle external rows so our reconciler never cheats by assuming row order
    random.shuffle(external_rows)

    return internal_rows, external_rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    internal_rows, external_rows = generate_datasets()
    write_csv(INTERNAL_CSV, internal_rows)
    write_csv(EXTERNAL_CSV, external_rows)

    print(f"Generated {len(internal_rows)} internal rows -> {INTERNAL_CSV}")
    print(f"Generated {len(external_rows)} external rows -> {EXTERNAL_CSV}")


if __name__ == "__main__":
    main()
