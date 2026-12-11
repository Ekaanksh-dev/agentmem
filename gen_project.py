import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "benchmark/sample_project")
packages = ["billing", "orders", "inventory", "notifications",
            "reports", "search", "payments", "shipping"]
parts = ["models", "service", "validators", "helpers"]

for pkg in packages:
    d = root / "app" / pkg
    d.mkdir(parents=True, exist_ok=True)
    (d / "__init__.py").write_text("")
    for part in parts:
        (d / f"{part}.py").write_text(
            f'"""{pkg} {part}."""\n\n\n'
            f"def {pkg}_{part}(data):\n"
            f'    """Handle {pkg} {part} logic."""\n'
            f'    return {{"module": "{pkg}", "part": "{part}", "data": data}}\n'
        )
print("done")
