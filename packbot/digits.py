def fa(value: object) -> str:
    """Write the digits of a value in Persian."""
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
