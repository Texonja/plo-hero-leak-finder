"""Format the judge's independent-test result."""


def validation_sentence(row):
    correct = f"{row['okay']:,}" if row["okay"] else "none"
    return (f"Test set: Sol confirmed {row['errors']:,} of {row['triggers']:,} flags, "
            f"{row['unclear']:,} unclear, {correct} judged correct.")
