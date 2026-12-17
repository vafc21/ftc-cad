`plate.glb` is the 60 x 40 x 6 mm plate of `src/lib/plate.py`, made by the real engine. To make it
again, run this in `app/` (it needs `engine/.venv`):

```sh
python3 -c 'import json, os; print(json.dumps({"op": "run", "sizes": None,
    "source": open("src/lib/plate.py").read(), "out_dir": os.getcwd()}))' |
  ../engine/.venv/bin/python -I -m ftccad_engine.worker
mv model.glb src/view/fixtures/plate.glb
```
