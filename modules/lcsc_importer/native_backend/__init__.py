"""Native built-in LCSC / EasyEDA component fetcher and KiCad converter."""

from modules.lcsc_importer.native_backend.easyeda_api import (
    EasyEDAComponentData,
    EasyEDASubpart,
    download_3d_obj,
    download_3d_step,
    fetch_easyeda_component,
)
from modules.lcsc_importer.native_backend.footprint_converter import (
    Model3DRef,
    convert_easyeda_footprint,
)
from modules.lcsc_importer.native_backend.model_3d_converter import convert_obj_to_vrml
from modules.lcsc_importer.native_backend.symbol_converter import convert_easyeda_symbol

__all__ = [
    "EasyEDAComponentData",
    "EasyEDASubpart",
    "Model3DRef",
    "convert_easyeda_footprint",
    "convert_easyeda_symbol",
    "convert_obj_to_vrml",
    "download_3d_obj",
    "download_3d_step",
    "fetch_easyeda_component",
]
