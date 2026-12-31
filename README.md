# RetroBake

RetroBake is a non-destructive, four-stage retro PBR texture pipeline for
Blender 5.3 and newer:

1. **Viewport Preview** — preview pixel-snapped UVs, posterization, and ordered
   dithering on a separate material.
2. **Cycles Baking** — bake up to nine maps: Base Color, Ambient Occlusion,
   Pointiness, Baked Lighting, Emission, Roughness, Metallic, Alpha, and Normal.
3. **Post-Processing** — use Blender's built-in NumPy to resize maps, posterize
   color maps, and dilate transparent UV margins without overwriting raw bakes.
4. **glTF / GLB Export** — export with the processed textures, `NEAREST`
   samplers, and vertex tangents when a normal map is used.

The baking, post-processing, and export stages use temporary data and preserve
the source materials and raw bake images.

## Requirements

- Blender 5.3.1 or newer.
- NumPy from Blender's bundled Python (no external Python packages required).

## Installation

1. Download `retrobake_blender-0.1.0.zip` from the project's GitHub Release.
2. Install the ZIP by either dragging it into Blender or choosing **Edit >
   Preferences > Get Extensions**, opening the menu in the top-right, and
   selecting **Install from Disk**.
3. Enable RetroBake, then open the 3D Viewport sidebar with `N` and select the
   **RetroBake** tab.

To build the ZIP locally on Windows, run `build.ps1` from the repository root.

## Roadmap

- Oklab and LUT-based quantization.
- Bayer and blue-noise dithering options.
- Per-channel processing rules.

## License

RetroBake is licensed under the GNU General Public License, version 3 or (at
your option) any later version. See [LICENSE](./LICENSE).
