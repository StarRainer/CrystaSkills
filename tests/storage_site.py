"""Offline storage page and upload fixtures."""

from urllib.parse import quote

SUCCESS = (b'{"success":true}', {})


def listing(path="", *, folders=(), files=(), available=100):
    prefix = "/" + path if path else ""
    html = (f'<input name="path" value="{prefix}"><span id="lblFolderSize">0</span>'
            f'<span id="lblMaxSize">{available}</span>')
    for icon, names in (("folder-open", folders), ("file", files)):
        for name in names:
            link = quote(f"/userfiles{prefix}/{name}")
            html += f'<a href="{link}"><span class="glyphicon-{icon}"></span></a>'
    return html
