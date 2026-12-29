# BlockBrush

A Blender add-on that turns meshes into Minecraft builds, lets you paint them block by block, and exports them as `.schem` files.

## Features

- **Mesh to blocks:** shell or solid fill, sized by target height or block size, with optional slabs and stairs. Live Update follows your model as you edit it.
- **Brushes:** Paint, Mix, Gradient, Add, Erase, Restore and Tree. Sphere, cube or flat disc shapes, Mirror X and a single-block mask.
- **Colour:** height gradients of up to 5 blocks (with presets), colours matched from your model, or terrain rules for snow, cliffs and water.
- **Textures:** load your Minecraft `.jar` for more accurate block colours.
- **Trees:** oak, big oak, birch, spruce, jungle, dark oak, acacia, cherry, willow and palm, with adjustable trunks, branches, roots and leaves.
- **Landscapes:** generate mountain terrain, then scatter forests and flowers.
- **Block list:** count the materials and copy the list.
- **Export:** Sponge `.schem` for Java 1.20.1, 1.20.4, 1.21.1 and 1.21.4, with rotate and mirror options.

## Requirements

Blender 5.0 or newer.

## Installation

1. Download `blockbrush.py`.
2. In Blender, open **Edit → Preferences → Add-ons**.
3. In the top-right menu, choose **Install from Disk**, pick the file and enable BlockBrush.
4. In the 3D View, press `N` and open the **BlockBrush** tab.

## Quick start

1. Select a mesh and press **Convert Selected**.
2. Choose a brush and press **Start Painting**.
3. Set your Minecraft version and press **Export .schem**.

## Painting controls

| Input | Action |
| --- | --- |
| Drag | Paint |
| `Ctrl` + click | Pick a block |
| `[` / `]` | Change brush size |
| `Ctrl` + `Z` | Undo |
| `Esc` | Stop painting |

## License

GPL-3.0-or-later

Not affiliated with Mojang or Microsoft.
