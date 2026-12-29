from __future__ import annotations

import asyncio
import base64
import gzip
import importlib
import os
from pathlib import Path
import subprocess
import sys
import time
import types
import zipfile

from anywidget import AnyWidget
import comm
from IPython.display import IFrame
import numpy as np
import pytest
import pyvista as pv
from pyvista import examples
from trame.app import get_server
from trame_vtk.tools.vtksz2html import HTML_VIEWER_PATH

from trame_pyvista import jupyter
from trame_pyvista.jupyter import _HTML_ONLY_KWARGS
from trame_pyvista.jupyter import EmbeddableWidget
from trame_pyvista.jupyter import TrameServerDownError
from trame_pyvista.jupyter import Widget
from trame_pyvista.jupyter import build_url
from trame_pyvista.jupyter import elegantly_launch
from trame_pyvista.jupyter import launch_server
from trame_pyvista.jupyter import show_trame
from trame_pyvista.ui import base_viewer
from trame_pyvista.ui import get_viewer
from trame_pyvista.ui import plotter_ui
from trame_pyvista.ui.vuetify2 import divider as vue2_divider
from trame_pyvista.ui.vuetify2 import select as vue2_select
from trame_pyvista.ui.vuetify2 import slider as vue2_slider
from trame_pyvista.ui.vuetify2 import text_field as vue2_text_field
from trame_pyvista.ui.vuetify3 import divider as vue3_divider
from trame_pyvista.ui.vuetify3 import select as vue3_select
from trame_pyvista.ui.vuetify3 import slider as vue3_slider
from trame_pyvista.ui.vuetify3 import text_field as vue3_text_field
from trame_pyvista.widgets import HAS_VTK_94
from trame_pyvista.widgets import PyVistaLocalView
from trame_pyvista.widgets import PyVistaRemoteLocalView
from trame_pyvista.widgets import PyVistaRemoteView
from trame_pyvista.widgets import _BasePyVistaView

pytestmark = [
    pytest.mark.filterwarnings(
        r'ignore:It is recommended to use web\.AppKey instances for '
        r'keys:aiohttp.web_exceptions.NotAppKeyWarning'
    ),
    pytest.mark.filterwarnings(
        r'ignore:Call to deprecated method GetData\. '
        r'\(Use ExportLegacyFormat, or GetOffsetsArray/GetConnectivityArray instead\.\)'
        ':DeprecationWarning:trame_vtk'
    ),
    pytest.mark.filterwarnings(
        r'ignore:Call to deprecated method GetSize\. '
        r'\(Use GetCapacity\(\) instead\)'
        r':DeprecationWarning:trame_vtk'
    ),
]


def test_set_jupyter_backend_trame():
    try:
        pv.global_theme.jupyter_backend = 'trame'
        assert pv.global_theme.jupyter_backend == 'trame'
        pv.global_theme.jupyter_backend = 'client'
        assert pv.global_theme.jupyter_backend == 'client'
        pv.global_theme.jupyter_backend = 'server'
        assert pv.global_theme.jupyter_backend == 'server'
    finally:
        pv.global_theme.jupyter_backend = None


def test_trame_server_launch():
    pv.set_jupyter_backend('trame')
    name = pv.global_theme.trame.jupyter_server_name
    elegantly_launch(name)
    server = get_server(name=name)
    assert server.running


def test_launch_server_with_jupyter_kernel_argv():
    # ipykernel passes ``--f=<connection file>``; a CLI parser that abbreviates
    # options rejects it as ambiguous (pyvista/pyvista#8040, trame-server 3.7-3.8.0).
    # trame ignores ``sys.argv`` once pytest is imported, so launch in a fresh process.
    code = (
        'import sys\n'
        "sys.argv = ['ipykernel_launcher.py', '--f=/tmp/kernel-1234.json']\n"
        'from trame.app import get_server\n'
        'from trame_pyvista.jupyter import elegantly_launch\n'
        "elegantly_launch('kernel-argv')\n"
        "assert get_server(name='kernel-argv').running\n"
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_launch_server_off_main_thread():
    # marimo run executes app cells in worker threads, where signal handlers cannot be installed.
    code = (
        'import threading, urllib.request\n'
        'from trame.app import get_server\n'
        'from trame_pyvista.jupyter import elegantly_launch\n'
        'def run():\n'
        "    elegantly_launch('off-main')\n"
        'thread = threading.Thread(target=run)\n'
        'thread.start()\n'
        'thread.join(60)\n'
        "port = get_server(name='off-main').port\n"
        "with urllib.request.urlopen(f'http://127.0.0.1:{port}/index.html', timeout=10) as r:\n"
        '    assert r.status == 200\n'
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_off_main_launches_share_one_loop_thread():
    code = (
        'import threading\n'
        'from trame_pyvista.jupyter import elegantly_launch\n'
        "for name in ('first', 'second'):\n"
        '    thread = threading.Thread(target=elegantly_launch, args=(name,))\n'
        '    thread.start()\n'
        '    thread.join(60)\n'
        "loops = [t for t in threading.enumerate() if t.name == 'trame-pyvista-server']\n"
        'assert len(loops) == 1, loops\n'
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_launch_server_keeps_signal_handlers():
    code = (
        'import signal\n'
        'from trame_pyvista.jupyter import elegantly_launch\n'
        'before = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}\n'
        "elegantly_launch('keep-signals')\n"
        'assert {sig: signal.getsignal(sig) for sig in before} == before\n'
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_elegantly_launch_inside_running_loop():
    # A Jupyter kernel runs cells while its event loop is running.
    code = (
        'import asyncio\n'
        'from trame.app import get_server\n'
        'from trame_pyvista.jupyter import elegantly_launch\n'
        'async def cell():\n'
        "    elegantly_launch('in-loop')\n"
        "    assert get_server(name='in-loop').running\n"
        'asyncio.run(cell())\n'
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_elegantly_launch_in_marimo_uses_server_thread():
    # marimo runs cells on its kernel loop, which a nested loop corrupts.
    code = (
        'import asyncio, sys\n'
        'from trame.app import get_server\n'
        'from trame_pyvista import jupyter\n'
        'jupyter._in_marimo = lambda: True\n'
        'async def cell():\n'
        "    jupyter.elegantly_launch('in-marimo')\n"
        "    assert get_server(name='in-marimo').running\n"
        "    assert 'nest_asyncio2' not in sys.modules\n"
        '    assert jupyter._server_event_loop is not None\n'
        'asyncio.run(cell())\n'
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_launch_server_uses_theme_port():
    code = (
        'import socket\n'
        'import pyvista as pv\n'
        'from trame.app import get_server\n'
        'from trame_pyvista.jupyter import elegantly_launch\n'
        'with socket.socket() as s:\n'
        "    s.bind(('127.0.0.1', 0))\n"
        '    port = s.getsockname()[1]\n'
        'pv.global_theme.trame.jupyter_server_port = port\n'
        "elegantly_launch('themed-port')\n"
        "assert get_server(name='themed-port').port == port\n"
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


def test_import_without_rca_or_vtklocal():
    """Importing the package loads neither trame-rca nor trame-vtklocal, both fail on VTK < 9.4."""
    code = (
        'import sys\n'
        "sys.modules['trame_rca.rca'] = None\n"
        "sys.modules['trame_vtklocal.module'] = None\n"
        'import trame_pyvista, trame.widgets.pyvista, trame_pyvista.apps\n'
        "assert 'trame.widgets.rca' not in sys.modules\n"
        "assert 'trame.widgets.vtklocal' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, 'PYVISTA_OFF_SCREEN': 'true'},
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ('name', 'module'),
    [('PyVistaRCAView', 'rca_view'), ('PyVistaWasmView', 'wasm_view')],
)
@pytest.mark.skipif(not HAS_VTK_94, reason='trame-rca and trame-vtklocal need VTK >= 9.4')
def test_lazy_view_attribute(name, module):
    """The VTK >= 9.4 views resolve lazily from both public modules."""
    from trame.widgets import pyvista as trame_pyvista_widgets

    from trame_pyvista import widgets

    view_cls = getattr(importlib.import_module(f'trame_pyvista.{module}'), name)
    assert getattr(widgets, name) is view_cls
    assert getattr(trame_pyvista_widgets, name) is view_cls
    assert name in dir(widgets)
    assert name in trame_pyvista_widgets.__all__


@pytest.mark.parametrize(
    ('name', 'match'),
    [('PyVistaRCAView', 'needs VTK >= 9.4'), ('PyVistaWasmView', 'is too old')],
)
@pytest.mark.skipif(HAS_VTK_94, reason='checks the error raised below VTK 9.4')
def test_lazy_view_old_vtk(name, match):
    """The VTK >= 9.4 views raise a version error on older VTK."""
    from trame.widgets import pyvista as trame_pyvista_widgets

    from trame_pyvista import widgets

    with pytest.raises(pv.VTKVersionError, match=match):
        getattr(widgets, name)
    with pytest.raises(pv.VTKVersionError, match=match):
        getattr(trame_pyvista_widgets, name)
    assert name not in trame_pyvista_widgets.__all__
    exec('from trame.widgets.pyvista import *', {})  # noqa: S102


@pytest.mark.parametrize('module', ['trame_pyvista.widgets', 'trame.widgets.pyvista'])
def test_lazy_view_missing_attribute(module):
    with pytest.raises(AttributeError, match=f"module '{module}' has no attribute 'missing'"):
        _ = importlib.import_module(module).missing


def test_export_html_embeds_viewer_and_scene():
    # trame-vtk 2.10.3 shipped a GitHub 404 page as the static viewer (#64).
    viewer = Path(HTML_VIEWER_PATH).read_text(encoding='utf-8')
    assert 'OfflineLocalView' in viewer
    assert 'Page not found' not in viewer
    assert len(viewer) > 500_000

    pl = pv.Plotter()
    pl.add_mesh(pv.Sphere())
    html = pl.trame.export_html(None).getvalue()
    assert 'OfflineLocalView.load(container, { base64Str })' in html
    assert len(html) > len(viewer)


def test_base_viewer_ui():
    pl = pv.Plotter(notebook=True)
    viewer = base_viewer.BaseViewer(pl)
    with pytest.raises(NotImplementedError):
        viewer.ui()


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
@pytest.mark.filterwarnings(
    'ignore:Suppress rendering on the plotter is changed to .*:UserWarning'
)
def test_trame_plotter_ui(client_type):
    # give different names for servers so different instances are created
    name = f'{pv.global_theme.trame.jupyter_server_name}-{client_type}'
    pv.set_jupyter_backend('trame')
    elegantly_launch(name, client_type=client_type)
    server = get_server(name=name)
    assert server.running

    pl = pv.Plotter(notebook=True)

    for mode in ['trame', 'client', 'server']:
        ui = plotter_ui(pl, mode=mode, server=server)
        assert isinstance(ui, _BasePyVistaView)

    # Test invalid mode
    mode = 'invalid'
    with pytest.raises(ValueError, match=f'`{mode}` is not a valid mode choice. Use one of: (.*)'):
        ui = plotter_ui(pl, mode=mode, server=server)

    # Test when mode and server are None
    ui = plotter_ui(pl)
    assert isinstance(ui, _BasePyVistaView)


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
def test_trame(client_type):
    # give different names for servers so different instances are created
    name = f'{pv.global_theme.trame.jupyter_server_name}-{client_type}'
    pv.set_jupyter_backend('trame')
    elegantly_launch(name, client_type=client_type)
    server = get_server(name=name)
    assert server.running

    pl = pv.Plotter(notebook=True)
    actor = pl.add_mesh(pv.Cone())
    widget = pl.show(return_viewer=True)
    assert isinstance(widget, Widget)

    if pv.global_theme.trame.server_proxy_enabled:
        assert pv.global_theme.trame.server_proxy_prefix in widget.src
    else:
        assert 'http://' in widget.src

    viewer = get_viewer(pl)

    for cp in ['xy', 'xz', 'yz', 'isometric']:
        getattr(viewer, f'view_{cp}')()
        cpos = list(pl.camera_position)
        pl.camera_position = cp[:3]
        assert cpos == pl.camera_position

    orig_value = actor.prop.show_edges
    server.state[viewer.EDGES] = not orig_value
    viewer.on_edge_visibility_change(**server.state.to_dict())
    assert actor.prop.show_edges != orig_value

    server.state[viewer.GRID] = True
    assert len(pl.actors) == 1
    viewer.on_grid_visibility_change(**server.state.to_dict())
    assert len(pl.actors) == 2
    server.state[viewer.GRID] = False
    viewer.on_grid_visibility_change(**server.state.to_dict())
    assert len(pl.actors) == 1

    server.state[viewer.OUTLINE] = True
    assert len(pl.actors) == 1
    viewer.on_outline_visibility_change(**server.state.to_dict())
    assert len(pl.actors) == 2
    server.state[viewer.OUTLINE] = False
    viewer.on_outline_visibility_change(**server.state.to_dict())
    assert len(pl.actors) == 1

    server.state[viewer.AXIS] = True
    assert pl.renderer.axes_actor is None
    viewer.on_axis_visibility_change(**server.state.to_dict())
    assert pl.renderer.axes_actor is not None
    server.state[viewer.AXIS] = False
    viewer.on_axis_visibility_change(**server.state.to_dict())

    server.state[viewer.SERVER_RENDERING] = False
    viewer.on_rendering_mode_change(**server.state.to_dict())
    server.state[viewer.SERVER_RENDERING] = True
    viewer.on_rendering_mode_change(**server.state.to_dict())

    assert viewer.actors == pl.actors

    # Test update methods
    viewer.update_image()
    viewer.reset_camera()
    viewer.push_camera()
    assert len(viewer.views) == 1

    viewer.export()
    assert isinstance(viewer.screenshot(), memoryview)


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
def test_trame_custom_menu_items(client_type):
    # give different names for servers so different instances are created
    name = f'{pv.global_theme.trame.jupyter_server_name}-{client_type}'
    pv.set_jupyter_backend('trame')
    elegantly_launch(name, client_type=client_type)
    server = get_server(name=name)
    assert server.running

    pl = pv.Plotter(notebook=True)
    algo = pv.ConeSource()
    mesh_actor = pl.add_mesh(algo)

    viewer = get_viewer(pl, server=server)

    # setup vuetify items
    slider = vue2_slider if client_type == 'vue2' else vue3_slider
    text_field = vue2_text_field if client_type == 'vue2' else vue3_text_field
    select = vue2_select if client_type == 'vue2' else vue3_select
    divider = vue2_divider if client_type == 'vue2' else vue3_divider

    # vuetify items to pass as argument
    def custom_tools():
        divider(vertical=True, classes='mx-1')
        slider(
            ('resolution', 3),
            'Resolution slider',
            min=3,
            max=20,
            step=1,
        )
        text_field(('resolution', 3), 'Resolution value', type='number')
        divider(vertical=True, classes='mx-1')
        select(
            model=('visibility', 'Show'),
            tooltip='Toggle visibility',
            items=['Visibility', ['Hide', 'Show']],
        )

    with viewer.make_layout(server, template_name=pl._id_name):
        viewer.ui(
            mode='trame',
            default_server_rendering=True,
            collapse_menu=False,
            add_menu_items=custom_tools,
        )

    src = build_url(server, ui=pl._id_name, host='localhost', protocol='http')
    widget = Widget(viewer, src, width='99%', height='600px')

    state, ctrl = server.state, server.controller
    ctrl.view_update = widget.viewer.update

    @state.change('resolution')
    def update_resolution(resolution, **kwargs):
        algo.resolution = resolution
        ctrl.view_update()

    @state.change('visibility')
    def set_visibility(visibility, **kwargs):
        toggle = {'Hide': 0, 'Show': 1}
        mesh_actor.visibility = toggle[visibility]
        ctrl.view_update()

    assert server.state['resolution'] == 3
    server.state.update({'resolution': 5, 'visibility': 'Hide'})
    server.state.flush()
    assert algo.resolution == 5
    assert not mesh_actor.visibility


def test_trame_jupyter_modes():
    pv.set_jupyter_backend('trame')

    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Cone())
    widget = pl.show(jupyter_backend='server', return_viewer=True)
    assert isinstance(widget, Widget)
    assert not pl.suppress_rendering
    assert not pl._closed

    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Cone())
    widget = pl.show(jupyter_backend='trame', return_viewer=True)
    assert isinstance(widget, Widget)
    assert not pl.suppress_rendering
    assert not pl._closed

    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Cone())
    widget = pl.show(jupyter_backend='client', return_viewer=True)
    assert isinstance(widget, Widget)
    assert pl.suppress_rendering
    assert not pl._closed


def test_trame_closed_plotter():
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Cone())
    pl.close()
    with pytest.raises(
        RuntimeError, match='The render window for this plotter has been destroyed'
    ):
        PyVistaRemoteLocalView(pl)


@pytest.mark.skipif(True, reason='#5262')
def test_trame_views():
    server = get_server('foo')

    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Cone())

    assert PyVistaRemoteLocalView(pl, trame_server=server)
    assert PyVistaRemoteView(pl, trame_server=server)
    assert PyVistaLocalView(pl, trame_server=server)


@pytest.mark.parametrize('backend', ['trame', 'html'])
def test_trame_jupyter_custom_size(backend):
    w, h = 200, 150
    pl = pv.Plotter(notebook=True, window_size=(w, h))
    _ = pl.add_mesh(pv.Cone())
    widget = pl.show(jupyter_backend=backend, return_viewer=True)
    html = widget.value
    assert f'max-width: {w}px' in html
    assert f'aspect-ratio: {w} / {h}' in html

    pl = pv.Plotter(notebook=True)
    pl.window_size = (w, h)
    _ = pl.add_mesh(pv.Cone())
    widget = pl.show(jupyter_backend=backend, return_viewer=True)
    html = widget.value
    assert f'max-width: {w}px' in html
    assert f'aspect-ratio: {w} / {h}' in html

    # Make sure that if size is default theme, it uses 99%/600px
    previous_size = pv.global_theme.window_size
    pv.global_theme.window_size = pv.themes.Theme().window_size
    try:
        pl = pv.Plotter(notebook=True)
        _ = pl.add_mesh(pv.Cone())
        widget = pl.show(jupyter_backend=backend, return_viewer=True)
        html = widget.value
        assert 'width: 100%' in html
        assert 'height: 600px' in html
    finally:
        pv.global_theme.window_size = previous_size


@pytest.mark.parametrize('backend', ['trame', 'html'])
def test_trame_marimo_default_size(backend, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip('marimo')
    monkeypatch.setattr(jupyter, '_in_marimo', lambda: True)
    monkeypatch.setattr(pv.global_theme, 'window_size', pv.themes.Theme().window_size)
    pl = pv.Plotter(notebook=True)
    _ = pl.add_mesh(pv.Cone())
    assert pl._window_size_unset
    widget = pl.show(jupyter_backend=backend, return_viewer=True)
    assert 'width: 100%; height: 576px;' in widget.value


@pytest.mark.parametrize('backend', ['trame', 'html'])
@pytest.mark.parametrize('window_size', [(400, 800), (1200, 900)])
def test_trame_marimo_keeps_explicit_size(backend, window_size, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip('marimo')
    monkeypatch.setattr(jupyter, '_in_marimo', lambda: True)
    w, h = window_size
    pl = pv.Plotter(notebook=True, window_size=window_size)
    _ = pl.add_mesh(pv.Cone())
    widget = pl.show(jupyter_backend=backend, return_viewer=True)
    assert f'max-width: {w}px; height: auto; aspect-ratio: {w} / {h};' in widget.value


def test_trame_jupyter_custom_handler():
    def handler(viewer, src, **kwargs):
        return IFrame(src, '75%', '500px')

    pl = pv.Plotter(notebook=True)
    _ = pl.add_mesh(pv.Cone())
    iframe = pl.show(
        jupyter_backend='trame',
        jupyter_kwargs={'handler': handler},
        return_viewer=True,
    )
    assert isinstance(iframe, IFrame)


def test_trame_int64():
    mesh = pv.Sphere()
    mesh['int64'] = np.arange(mesh.n_cells, dtype=np.int64)

    pl = pv.Plotter(notebook=True)
    _ = pl.add_mesh(mesh, scalars='int64')
    widget = pl.show(
        jupyter_backend='trame',
        return_viewer=True,
    )
    # Basically just assert that it didn't error out
    assert isinstance(widget, Widget)


def test_trame_export_html(tmpdir):
    filename = str(tmpdir.join('tmp.html'))
    pl = pv.Plotter()
    pl.add_mesh(pv.Wavelet())
    pl.trame.export_html(filename)
    assert Path(filename).is_file()


def test_export_single(tmpdir):
    filename = str(tmpdir.mkdir('tmpdir').join('scene-single'))
    data = examples.load_airplane()
    # Create the scene
    pl = pv.Plotter()
    pl.add_mesh(data)
    pl.trame.export_vtksz(filename)
    # Now make sure the file is there
    assert Path(f'{filename}').is_file()


def test_export_multi(tmpdir):
    filename = str(tmpdir.mkdir('tmpdir').join('scene-multi'))
    multi = pv.MultiBlock()
    # Add examples
    multi.append(examples.load_ant())
    multi.append(examples.load_sphere())
    multi.append(examples.load_uniform())
    multi.append(examples.load_airplane())
    multi.append(examples.load_rectilinear())
    # Create the scene
    pl = pv.Plotter()
    pl.add_mesh(multi)
    pl.trame.export_vtksz(filename)
    # Now make sure the file is there
    assert Path(f'{filename}').is_file()


def test_export_texture(tmpdir):
    filename = str(tmpdir.mkdir('tmpdir').join('scene-texture'))
    data = examples.load_globe()
    texture = examples.load_globe_texture()
    # Create the scene
    pl = pv.Plotter()
    pl.add_mesh(data, texture=texture)
    pl.trame.export_vtksz(filename)
    # Now make sure the file is there
    assert Path(f'{filename}').is_file()


def test_export_verts(tmpdir):
    filename = str(tmpdir.mkdir('tmpdir').join('scene-verts'))
    data = pv.PolyData(np.random.default_rng().random((100, 3)))
    # Create the scene
    pl = pv.Plotter()
    pl.add_mesh(data)
    pl.trame.export_vtksz(filename)
    # Now make sure the file is there
    assert Path(f'{filename}').is_file()


def test_export_color(tmpdir):
    filename = str(tmpdir.mkdir('tmpdir').join('scene-color'))
    data = examples.load_airplane()
    # Create the scene
    pl = pv.Plotter()
    pl.add_mesh(data, color='yellow')
    pl.trame.export_vtksz(filename)
    # Now make sure the file is there
    assert Path(f'{filename}').is_file()


def test_embeddable_widget():
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    widget = pl.show(jupyter_backend='html', return_viewer=True)
    # Basically just assert that it didn't error out
    assert isinstance(widget, EmbeddableWidget)


def _show_html(**kwargs):
    """Return the html backend widget of a sphere plot."""
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    return pl.show(jupyter_backend='html', return_viewer=True, jupyter_kwargs=kwargs)


def test_scene_esm_with_page_carries_gzipped_page():
    esm = jupyter._scene_esm_with_page()
    assert esm.startswith(f'const VIEWER_PAGE_GZ = "{jupyter._viewer_page_gz()}";')
    assert esm.split('\n', 1)[1] == jupyter._SCENE_ESM.split('\n', 1)[1]
    assert len(esm) < len(Path(HTML_VIEWER_PATH).read_text(encoding='utf-8')) / 2


def test_embeddable_widgets_share_viewer_page():
    first, second = _show_html(), _show_html()
    page = first._viewer_page
    assert page is second._viewer_page
    assert page.html_gz == jupyter._viewer_page_gz()
    html_gz = base64.b64decode(page.html_gz)
    assert gzip.decompress(html_gz) == Path(HTML_VIEWER_PATH).read_bytes()
    assert len(html_gz) < len(gzip.decompress(html_gz)) / 2
    assert base64.b64decode(first.scene)[:2] == b'PK'
    assert first.get_state()['_viewer_page'] == f'IPY_MODEL_{page.model_id}'


def test_viewer_page_sends_plain_html_on_request():
    page = _show_html()._viewer_page
    assert page.html == ''
    page.set_state({'plain': True})
    try:
        assert page.html == Path(HTML_VIEWER_PATH).read_text(encoding='utf-8')
    finally:
        page.close()


@pytest.mark.parametrize('close', ['widget', 'comm'])
def test_embeddable_widget_replaces_closed_viewer_page(close):
    old = _show_html()._viewer_page
    if close == 'widget':
        old.close()
    else:
        msg = {'content': {'comm_id': old.comm.comm_id, 'data': {}}}
        comm.get_comm_manager().comm_close(None, None, msg)
    first, second = _show_html(), _show_html()
    assert first._viewer_page is not old
    assert first._viewer_page is second._viewer_page


def test_embeddable_widget_value():
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    widget = pl.show(jupyter_backend='html', return_viewer=True)
    src = pl.trame.export_html(filename=None).getvalue()
    exported_scene = src.split('const base64Str = "')[1].split('"')[0]
    src = src.replace(exported_scene, widget.scene)
    src = src.replace('&', '&amp;').replace('"', '&quot;')
    border = 'border: 1px solid rgb(221,221,221);'
    assert widget.value == (
        f'<iframe srcdoc="{src}" class="pyvista" '
        f'style="width: 100%; height: 600px; box-sizing: border-box; display: block; {border}">'
        '</iframe>'
    )


def test_embeddable_widget_ignores_html_kwargs():
    with pytest.warns(
        UserWarning, match=r'Ignoring `style`, `description`, `description_tooltip`'
    ):
        widget = _show_html(
            style={'background': 'red'}, description='sphere', description_tooltip='a'
        )
    assert isinstance(widget, EmbeddableWidget)


@pytest.mark.parametrize(
    ('width', 'height', 'expected'),
    [
        ('100%', '600px', 'width: 100%; height: 600px;'),
        (
            '800px',
            '400px',
            'width: 100%; max-width: 800px; height: auto; aspect-ratio: 800 / 400;',
        ),
        ('80em', '400px', 'width: 80em; height: 400px;'),
    ],
)
def test_iframe_style(width, height, expected):
    style = jupyter._iframe_style(width, height)
    assert style.startswith(expected)
    assert 'box-sizing: border-box; display: block;' in style


@pytest.mark.parametrize(('width', 'height'), [('100%', '800px'), ('400px', '800px')])
def test_iframe_style_same_in_marimo(monkeypatch: pytest.MonkeyPatch, width, height):
    expected = jupyter._iframe_style(width, height)
    monkeypatch.setattr(jupyter, '_in_marimo', lambda: True)
    assert jupyter._iframe_style(width, height) == expected


def test_widget_is_anywidget():
    widget = Widget(None, 'http://x', width='10px', height='20px')
    assert isinstance(widget, AnyWidget)
    assert widget.get_state()['value'] == widget.value
    assert widget.value == (
        '<iframe src="http://x" class="pyvista" '
        'style="width: 100%; max-width: 10px; height: auto; aspect-ratio: 10 / 20; '
        'box-sizing: border-box; display: block; border: 1px solid rgb(221,221,221);" '
        'scrolling="no"></iframe>'
    )


@pytest.mark.parametrize('key', _HTML_ONLY_KWARGS)
def test_widget_ignores_html_kwargs(key):
    with pytest.warns(UserWarning, match=rf'Ignoring `{key}`: no effect'):
        widget = Widget(None, 'http://x', **{key: 'x'})
    assert key not in widget.get_state()


def test_marimo_esm_carries_the_viewer_page(monkeypatch: pytest.MonkeyPatch):
    from trame_pyvista import jupyter

    pytest.importorskip('marimo')
    monkeypatch.setattr(jupyter, '_in_marimo', lambda: True)
    first, second = _show_html(), _show_html()
    assert first._viewer_page is None
    assert first._esm == second._esm == jupyter._scene_esm_with_page()
    assert f'const VIEWER_PAGE_GZ = "{jupyter._viewer_page_gz()}";' in first._esm
    monkeypatch.setattr(jupyter, '_in_marimo', lambda: False)
    widget = _show_html()
    assert widget._esm == jupyter._SCENE_ESM
    assert widget._viewer_page is jupyter._get_viewer_page()


@pytest.mark.parametrize('version', ['0.14.12', '0.23.13'])
def test_old_marimo_warns_once(monkeypatch: pytest.MonkeyPatch, version: str):
    from trame_pyvista import jupyter

    marimo = pytest.importorskip('marimo')
    monkeypatch.setattr(jupyter, '_in_marimo', lambda: True)
    monkeypatch.setattr(marimo, '__version__', version)
    jupyter._warn_old_marimo.cache_clear()
    with pytest.warns(UserWarning, match=rf'marimo {version} sends the viewer page'):
        _show_html()
    _show_html()
    jupyter._warn_old_marimo.cache_clear()
    monkeypatch.setattr(marimo, '__version__', jupyter._MARIMO_FLOOR)
    _show_html()
    jupyter._warn_old_marimo.cache_clear()


def test_in_marimo(monkeypatch: pytest.MonkeyPatch):
    from trame_pyvista import jupyter

    marimo = pytest.importorskip('marimo')
    assert jupyter._in_marimo() is False
    monkeypatch.setattr(marimo, 'running_in_notebook', lambda: True)
    assert jupyter._in_marimo() is True
    monkeypatch.delitem(sys.modules, 'marimo')
    assert jupyter._in_marimo() is False


def test_marimo_script_run_shares_the_viewer_page():
    marimo = pytest.importorskip('marimo')
    app = marimo.App()

    @app.cell
    def _():
        import pyvista as pv

        from trame_pyvista import jupyter

        in_marimo = jupyter._in_marimo()
        pl = pv.Plotter()
        pl.add_mesh(pv.Sphere())
        widget = pl.trame.show(mode='html')
        return in_marimo, jupyter, widget

    _, defs = app.run()
    assert defs['in_marimo'] is False
    assert defs['widget']._esm == defs['jupyter']._SCENE_ESM
    assert defs['widget']._viewer_page is defs['jupyter']._get_viewer_page()


def test_anywidget_raises(monkeypatch: pytest.MonkeyPatch):
    from trame_pyvista import jupyter

    monkeypatch.setattr(jupyter, 'AnyWidget', object)
    monkeypatch.setattr(jupyter, 'HTML', object)
    with pytest.raises(ImportError, match=r"pip install 'pyvista\[jupyter\]'"):
        jupyter.Widget(viewer=None, src=None)

    with pytest.raises(ImportError, match=r"pip install 'pyvista\[jupyter\]'"):
        jupyter.EmbeddableWidget(plotter=None, width=None, height=None)


def test_ipywidgets_fallback_is_deprecated(monkeypatch: pytest.MonkeyPatch):
    from ipywidgets import HTML

    from trame_pyvista import jupyter

    viewer = object()
    expected = jupyter.Widget(viewer, 'http://x', width='10px', height='20px')
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    # Both exports stamp their zip entries with the same time
    clock = types.SimpleNamespace(time=lambda: 1_700_000_000.0, localtime=time.localtime)
    monkeypatch.setattr(zipfile, 'time', clock)
    expected_scene = jupyter.EmbeddableWidget(pl, width='100%', height='600px')

    monkeypatch.setattr(jupyter, 'AnyWidget', object)
    with pytest.warns(FutureWarning, match=r'ipywidgets alone is deprecated'):
        widget = jupyter.Widget(
            viewer, 'http://x', width='10px', height='20px', description='sphere'
        )
    assert type(widget) is jupyter._HTMLWidget
    assert isinstance(widget, HTML)
    assert widget.value == expected.value
    assert widget.description == 'sphere'
    assert widget.viewer is viewer
    assert widget.src == 'http://x'

    with pytest.warns(FutureWarning, match=r'ipywidgets alone is deprecated'):
        scene = jupyter.EmbeddableWidget(pl, width='100%', height='600px')
    assert type(scene) is jupyter._HTMLEmbeddableWidget
    assert scene.value == expected_scene.value


def test_launch_server_defaults():
    server = launch_server()
    assert server.name == pv.global_theme.trame.jupyter_server_name


def test_build_url_server_proxy():
    server = get_server(name=pv.global_theme.trame.jupyter_server_name)
    src = build_url(server, ui='abc', server_proxy_enabled=True, server_proxy_prefix='proxy/')
    assert src == f'proxy/{server.port}/index.html?ui=abc&reconnect=auto'
    src = build_url(server, server_proxy_enabled=True, server_proxy_prefix='proxy/')
    assert src == f'proxy/{server.port}/index.html?reconnect=auto'


@pytest.mark.parametrize('mode', ['trame', 'html'])
def test_show_trame_host_and_protocol(mode):
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    widget = show_trame(pl, mode=mode, host='example.test', protocol='https')
    if mode == 'trame':
        assert widget.src.startswith('https://example.test:')
        assert f'src="{widget.src}"' in widget.value


def test_show_trame_handler_gets_host_and_protocol():
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    received = show_trame(
        pl, mode='trame', host='example.test', protocol='https', handler=lambda *_, **kw: kw
    )
    assert received['host'] == 'example.test'
    assert received['protocol'] == 'https'


def test_widget_iframe_attrs():
    widget = Widget(None, 'about:blank', iframe_attrs={'allow': 'fullscreen'})
    assert 'allow="fullscreen"' in widget.value


def test_html_widget_passes_anywidget_kwargs():
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    widget = show_trame(pl, mode='html', layout={'width': '50%'})
    assert widget.layout.width == '50%'


def test_build_url_colab(monkeypatch: pytest.MonkeyPatch):
    server = get_server(name=pv.global_theme.trame.jupyter_server_name)
    calls = []

    def eval_js(script):
        calls.append(script)
        return 'https://8080-colab.example.dev/'

    output = types.ModuleType('google.colab.output')
    output.eval_js = eval_js
    monkeypatch.setitem(sys.modules, 'google.colab', types.ModuleType('google.colab'))
    monkeypatch.setitem(sys.modules, 'google.colab.output', output)
    src = build_url(server, ui='abc', server_proxy_enabled=False)
    assert src == 'https://8080-colab.example.dev/index.html?ui=abc&reconnect=auto'
    assert calls == [f'google.colab.kernel.proxyPort({server.port})']


def test_elegantly_launch_requires_nest_asyncio(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, 'nest_asyncio2', None)
    with pytest.raises(ImportError, match='Please install `nest_asyncio2`'):
        elegantly_launch('never')


def test_show_trame_closed_plotter():
    pl = pv.Plotter(notebook=True)
    pl.close()
    with pytest.raises(RuntimeError, match='has been destroyed'):
        show_trame(pl)


def test_show_trame_named_server_down():
    pl = pv.Plotter(notebook=True)
    with pytest.raises(TrameServerDownError, match='Trame server has not launched'):
        show_trame(pl, name='never-launched')


@pytest.mark.parametrize('view_cls', [PyVistaLocalView, PyVistaRemoteLocalView, PyVistaRemoteView])
def test_view_export_html(view_cls):
    name = pv.global_theme.trame.jupyter_server_name
    elegantly_launch(name)
    server = get_server(name=name)
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    view = view_cls(pl, trame_server=server)
    html = view.export_html()
    assert isinstance(html, bytes)
    assert b'OfflineLocalView' in html
    view.update_camera()
    view.update_image()


def test_component_export_html_keeps_uppercase_suffix(tmp_path):
    """An uppercase ``.HTML`` extension is kept as given."""
    pl = pv.Plotter()
    pl.add_mesh(pv.Sphere())
    pl.trame.export_html(tmp_path / 'scene.HTML')

    assert [path.name for path in tmp_path.iterdir()] == ['scene.HTML']


def test_component_export_html_adds_suffix(tmp_path):
    pl = pv.Plotter()
    pl.add_mesh(pv.Sphere())
    pl.trame.export_html(tmp_path / 'scene')
    assert (tmp_path / 'scene.html').is_file()


def test_component_show():
    pv.set_jupyter_backend('trame')
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Sphere())
    assert isinstance(pl.trame.show(), Widget)


def test_get_viewer_default_server():
    pl = pv.Plotter(notebook=True)
    viewer = get_viewer(pl)
    assert viewer.server is get_server()


def test_viewer_parallel_projection():
    pl = pv.Plotter(notebook=True)
    viewer = get_viewer(pl)
    viewer.on_parallel_projection_change(**{viewer.PARALLEL: True})
    assert pl.renderer.parallel_projection
    viewer.on_parallel_projection_change(**{viewer.PARALLEL: False})
    assert not pl.renderer.parallel_projection


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
@pytest.mark.parametrize('mode', ['client', 'server'])
def test_viewer_first_flush_keeps_scene(client_type, mode, monkeypatch: pytest.MonkeyPatch):
    """Flushing a new viewer's toolbar state leaves the scene and the views untouched."""
    server = get_server(f'first_flush_{client_type}_{mode}', client_type=client_type)
    server.state.ready()
    pl = pv.Plotter(notebook=True)
    actor = pl.add_mesh(pv.Cone(), show_edges=True)
    pl.show_bounds()
    pl.add_bounding_box()
    pl.show_axes()
    pl.enable_parallel_projection()
    viewer = get_viewer(pl, server=server)
    calls = []
    for name in ['update', 'update_camera', 'update_image']:
        monkeypatch.setattr(viewer, name, lambda name=name, **_: calls.append(name))
    viewer.ui(mode=mode)
    server.state.flush()
    assert calls == []
    assert actor.prop.show_edges
    assert pl.renderer.cube_axes_actor is not None
    assert pl.renderer._box_object is not None
    assert pl.renderer.axes_widget.GetEnabled()
    assert pl.renderer.parallel_projection
    for name in ['EDGES', 'GRID', 'OUTLINE', 'AXIS', 'PARALLEL']:
        assert server.state[getattr(viewer, name)] is True


def test_viewer_rendering_mode_change_pushes_camera_on_switch(monkeypatch: pytest.MonkeyPatch):
    """Only a switch to client rendering pushes the camera."""
    pl = pv.Plotter(notebook=True)
    viewer = get_viewer(pl)
    viewer.ui(mode='server')
    calls = []
    monkeypatch.setattr(viewer, 'update_camera', lambda **_: calls.append(1))
    viewer.on_rendering_mode_change(**{viewer.SERVER_RENDERING: True})
    assert calls == []
    viewer.on_rendering_mode_change(**{viewer.SERVER_RENDERING: False})
    viewer.on_rendering_mode_change(**{viewer.SERVER_RENDERING: False})
    assert calls == [1]
    viewer.on_rendering_mode_change(**{viewer.SERVER_RENDERING: True})
    viewer.on_rendering_mode_change(**{viewer.SERVER_RENDERING: False})
    assert calls == [1, 1]


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
def test_viewer_first_flush_keeps_later_scene_change(client_type):
    """A scene change made after ``ui()`` survives the first flush."""
    server = get_server(f'first_flush_later_change_{client_type}', client_type=client_type)
    server.state.ready()
    pl = pv.Plotter(notebook=True)
    actor = pl.add_mesh(pv.Cone())
    viewer = get_viewer(pl, server=server)
    viewer.ui(mode='server')
    actor.prop.show_edges = True
    pl.camera.tight()
    server.state.flush()
    assert actor.prop.show_edges
    assert pl.renderer.parallel_projection


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
def test_viewer_edge_toggle_reaches_later_actor(client_type):
    """Turning edges on reaches every actor, including one added after ``ui()``."""
    server = get_server(f'edge_toggle_later_actor_{client_type}', client_type=client_type)
    server.state.ready()
    pl = pv.Plotter(notebook=True)
    cone = pl.add_mesh(pv.Cone())
    viewer = get_viewer(pl, server=server)
    viewer.ui(mode='server')
    server.state.flush()
    sphere = pl.add_mesh(pv.Sphere(), show_edges=True)
    server.state[viewer.EDGES] = True
    server.state.flush()
    assert cone.prop.show_edges
    assert sphere.prop.show_edges


def test_viewer_export_requires_a_view():
    pl = pv.Plotter(notebook=True)
    with pytest.raises(TypeError, match='cannot be exported'):
        get_viewer(pl).export()


def test_viewer_animate():
    pl = pv.Plotter(notebook=True)
    viewer = get_viewer(pl, animate=True)
    viewer.animation_delay = 0
    calls = []
    viewer.update = lambda **_: calls.append(1)

    async def run_briefly():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(viewer._animate(), timeout=0.05)

    asyncio.run(run_briefly())
    assert calls


def test_sphinx_ext_setup():
    from unittest.mock import MagicMock

    from trame_pyvista import sphinx_ext

    app = MagicMock()
    meta = sphinx_ext.setup(app)
    app.add_directive.assert_called_once_with('offlineviewer', sphinx_ext.OfflineViewerDirective)
    assert meta['parallel_read_safe']


def _axis_viewer(pl, mode):
    """Build a single-view UI for ``pl`` and return its viewer and view."""
    name = pv.global_theme.trame.jupyter_server_name
    elegantly_launch(name)
    server = get_server(name=name)
    pl.add_mesh(pv.Sphere())
    plotter_ui(pl, mode=mode, server=server)
    viewer = get_viewer(pl, suppress_rendering=pl.suppress_rendering)
    (view,) = viewer.views
    return viewer, view


@pytest.mark.parametrize(
    ('mode', 'view_cls'), [('client', PyVistaLocalView), ('trame', PyVistaRemoteLocalView)]
)
def test_axis_visibility_registers_axes_widgets(mode, view_cls, monkeypatch: pytest.MonkeyPatch):
    """Toggling the axes passes every renderer's axes widget to the view's set_widgets."""
    pl = pv.Plotter(notebook=True, shape=(1, 2))
    viewer, view = _axis_viewer(pl, mode)
    assert type(view) is view_cls
    calls = []
    monkeypatch.setattr(view, 'set_widgets', calls.append)
    viewer.on_axis_visibility_change(**{viewer.AXIS: True})
    viewer.on_axis_visibility_change(**{viewer.AXIS: False})
    widgets = [ren.axes_widget for ren in pl.renderers]
    assert len(widgets) == 2
    assert None not in widgets
    assert calls == [widgets, widgets]


def test_axis_visibility_skips_renderers_without_axes(monkeypatch: pytest.MonkeyPatch):
    """Renderers that never showed axes contribute no widget."""
    pl = pv.Plotter(notebook=True, shape=(1, 2))
    pl.renderers[0].show_axes()
    viewer, view = _axis_viewer(pl, 'client')
    calls = []
    monkeypatch.setattr(view, 'set_widgets', calls.append)
    viewer.on_axis_visibility_change(**{viewer.AXIS: False})
    assert pl.renderers[1].axes_widget is None
    assert calls == [[pl.renderers[0].axes_widget]]


@pytest.mark.parametrize(
    ('mode', 'patched', 'expected'),
    [
        pytest.param('client', ['update'], ['update'], id='client'),
        pytest.param(
            'trame',
            ['update', 'update_geometry', 'update_image'],
            ['update_geometry', 'update_image'],
            id='trame',
        ),
        pytest.param('server', ['update'], ['update'], id='server'),
    ],
)
def test_axis_visibility_pushes_each_view_once(
    mode, patched, expected, monkeypatch: pytest.MonkeyPatch
):
    """Toggling the axes sends each view's scene and image to the client once."""
    viewer, view = _axis_viewer(pv.Plotter(notebook=True), mode)
    calls = []
    for name in patched:
        method = getattr(view, name)

        def record(*args, _name=name, _method=method, **kwargs):
            """Record the call and forward it."""
            calls.append(_name)
            return _method(*args, **kwargs)

        monkeypatch.setattr(view, name, record)
    viewer.on_axis_visibility_change(**{viewer.AXIS: True})
    assert calls == expected


def test_axis_visibility_remote_view_has_no_widgets(capsys: pytest.CaptureFixture[str]):
    """Toggling the axes on a server-rendered view reports no missing attribute."""
    viewer, view = _axis_viewer(pv.Plotter(notebook=True), 'server')
    assert type(view) is PyVistaRemoteView
    capsys.readouterr()
    viewer.on_axis_visibility_change(**{viewer.AXIS: True})
    viewer.on_axis_visibility_change(**{viewer.AXIS: False})
    assert capsys.readouterr().out == ''


@pytest.mark.parametrize('view_cls', [PyVistaLocalView, PyVistaRemoteLocalView])
def test_view_export_html_without_data(view_cls, monkeypatch: pytest.MonkeyPatch):
    name = pv.global_theme.trame.jupyter_server_name
    elegantly_launch(name)
    server = get_server(name=name)
    pl = pv.Plotter(notebook=True)
    view = view_cls(pl, trame_server=server)
    monkeypatch.setattr(view, 'export', lambda **_: None, raising=False)
    monkeypatch.setattr(view, 'export_geometry', lambda **_: None, raising=False)
    with pytest.raises(ValueError, match='No data to write'):
        view.export_html()


def test_viewer_seeds_toggles_from_any_subplot():
    """A toggle starts on when a subplot other than the active one shows it."""
    pl = pv.Plotter(notebook=True, shape=(1, 2))
    pl.add_mesh(pv.Cone())
    pl.show_bounds()
    pl.add_bounding_box()
    pl.enable_parallel_projection()
    pl.subplot(0, 1)
    pl.add_mesh(pv.Sphere())
    viewer = get_viewer(pl)
    for name in ['GRID', 'OUTLINE', 'PARALLEL']:
        assert viewer.server.state[getattr(viewer, name)] is True


@pytest.mark.parametrize('client_type', ['vue2', 'vue3'])
def test_viewer_ui_controls_alone_skips_initial_camera_push(client_type, monkeypatch):
    """Toolbar controls placed without ``ui()`` push no camera on the first flush."""
    server = get_server(f'ui_controls_alone_{client_type}', client_type=client_type)
    server.state.ready()
    pl = pv.Plotter(notebook=True)
    pl.add_mesh(pv.Cone())
    viewer = get_viewer(pl, server=server)
    calls = []
    monkeypatch.setattr(viewer, 'update_camera', lambda **_: calls.append(1))
    with viewer.make_layout(server, template_name=pl._id_name):
        viewer.ui_controls(mode='trame', default_server_rendering=False)
    server.state.flush()
    assert calls == []
    server.state[viewer.SERVER_RENDERING] = True
    server.state.flush()
    server.state[viewer.SERVER_RENDERING] = False
    server.state.flush()
    assert calls == [1]
