# LittlePGH

LittlePGH is an illustrated, explorable map of Pittsburgh in the spirit of [smallsf.com](https://smallsf.com) — a hand-drawn-feeling city you can pan and zoom around, assembled from AI-rendered map tiles stitched together into one continuous illustration.

## Status

Cranberry Township is fully drawn (645 tiles) but not published yet. Pittsburgh is still a 9-tile experiment.

![Cranberry Township, drawn](docs/samples/cranberry_township_drawn.jpg)

See [docs/HANDOFF.md](docs/HANDOFF.md) for what exists and how to run it, [docs/CRANBERRY.md](docs/CRANBERRY.md) for the Cranberry Township pipeline, and the open issues for the plans.

## API keys

API keys are read from environment variables (e.g. `GEMINI_API_KEY`). Never commit keys or `.env` files to this repository.
