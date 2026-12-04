# Lettering defaults off

`lettering_enabled()` defaults off (`INKSTONE_LETTERING=0`). The image stage paints a blank page; spoken text is a later local overlay, used only when lettering is turned on. The letter stage id includes that flag, so switching the flag invalidates lettering and leaves the blank art cached.
