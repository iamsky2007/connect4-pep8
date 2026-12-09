# Connect 4 — PEP 8 Refactoring

A Python implementation of the classic **Connect 4** game, refactored from a monolithic script into a clean, modular, PEP 8–compliant codebase.

## Repository Structure

| File | Description |
| :--- | :--- |
| `connect4_original.py` | Original unedited Connect 4 source code |
| `connect4.py` | Refactored, PEP 8–compliant Connect 4 implementation |
| `lint_before.txt` | Linter (`flake8`) report for the original code |
| `lint_after.txt` | Linter (`flake8`) report for the refactored code (0 issues) |
| `REFLECTION.md` | Summary of refactoring decisions and PEP 8 improvements |
| `README.md` | Project overview and execution instructions |
| `.gitignore` | Files and directories ignored by Git |

## Requirements

- Python 3.8 or higher (uses only the Python standard library)
- `flake8` (optional, for running style checks)

## How to Run

Run the refactored version:
```bash
python connect4.py