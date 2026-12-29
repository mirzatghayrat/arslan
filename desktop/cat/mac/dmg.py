# The window that opens with the disk image (dmgbuild): the app, and the Applications folder to drag it to.
format = "UDZO"
files = ["build/Comma.app"]
symlinks = {"Applications": "/Applications"}
icon = "mac/comma.icns"
background = "#f4f4f2"
window_rect = ((240, 240), (560, 340))
icon_size = 128
text_size = 13
icon_locations = {"Comma.app": (160, 150), "Applications": (400, 150)}
