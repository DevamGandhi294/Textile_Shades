# Colour outline scripts (research prototypes)

None of these change the app yet. They are standalone scripts, not edits to `layer_pipeline.py`.

Install: `pip install opencv-python-headless numpy vtracer`

## Main flow (use these two)
1. `colour_black_outlines.py ORIGINAL.png BLACK_OUTLINE.png OUT_DIR`
   Black outline from ChatGPT + original design -> one transparent PNG per colour (+ preview.png).
2. `layers_to_svg.py OUT_DIR SVG_DIR`
   Every PNG layer -> sharp vector SVG layer (+ all_layers.svg).

Settings at the top of colour_black_outlines.py: SAME (how close shades merge), MAX_LAYERS.

## Earlier experiments
- `split_by_colour.py IMAGE OUT_DIR`: split a coloured-outline image by its own colours, pixels untouched.
- `sharpen_layers.py LAYER_DIR OUT_DIR`: those layers -> solid-colour vector SVGs.
- `outline_from_colours.py PHOTO OUT.png`: outlines straight from a photo's colours, no AI.

## Colour layers: region_layers.py (used by the website)

Colour designs no longer need an AI drawing: the shapes are found in the photo itself and every shape's border is
drawn in its own colour (see the top of `region_layers.py` for the steps). `AI_LAYERS_METHOD=ai` in `.env` goes back to
the older way (an AI tracing coloured by `colour_black_outlines.py`). Line designs are still traced by the AI.

```
python tools/make_layer_test.py            # draws samples/08_layer_test.png: 12 hard cases in one design
python tools/score_layers.py out           # measures both methods on it and writes the pictures to ./out
python tests/api_test.py colour_layers hard_case big_shape   # only the tests of this part
```
