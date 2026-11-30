**Terminal 1 — start the server.** Set `WFPH_HTTP_BEARER_TOKEN` in your gitignored `.env` to a random secret (`openssl rand -hex 32` generates one). Keep `OPENAI_API_KEY` exported in this terminal.


```bash
WFPH_ALLOW_LOCAL_FILES=true WFPH_LOCAL_FILES_ROOT="$PWD/example_data" \
  uv run --env-file .env wfph-mcp --transport http --host 127.0.0.1 --port 8000
```


**Terminal 2 — send requests.** Run from the repo root and replace `view1.jpg` and `view2.jpg` with actual filenames.


```bash
uv run --env-file .env python local_test.py --area wall_base_6in

photos="example_data/WFP24003810/Six Inch Vertical Photos"
uv run --env-file .env python local_test.py --area wall_base_6in \
  --context "Two angles of the same wall base" \
  "$photos/view1.jpg" "$photos/view2.jpg"
```


The server runs locally, but the photo assessment sends the normalized images to OpenAI. The JSON’s `photos` entries show the original and sent dimensions.