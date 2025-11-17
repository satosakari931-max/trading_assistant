def format_currency(amount):
    return f"${amount:,.2f}"

def log_activity(message):
    with open("activity.log", "a") as log_file:
        log_file.write(f"{message}\n")