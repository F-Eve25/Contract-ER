# Contract Filler

    pip install -r requirements.txt
    flask --app app run          # http://127.0.0.1:5000

1. Upload a CSV (pick the lookup column, e.g. a name or ID column).
2. Upload a tagged .docx or .pdf template.
3. Search a name/ID, click Generate.

Tag syntax lives in `tags.py` (`TAG_RE`): `~<column|\` and `@column$` both work.
Set SECRET_KEY in the environment before deploying. Data is stored in `instance/`.
