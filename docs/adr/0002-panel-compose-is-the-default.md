# Panel compose is the default

`render_mode()` defaults to `panel_compose`: each panel is its own image, and layout geometry is drawn in code. `finished_page` remains an explicit mode. `storyboard` runs only when `INKSTONE_RENDER_MODE` asks for it.

One finished-page bitmap could not hold panel boundaries, cast count, and style at once. Cropping one master painting into panels was tried as a prototype and was not adopted: a crop cannot show a different moment per panel. Programmatic gutters can.
