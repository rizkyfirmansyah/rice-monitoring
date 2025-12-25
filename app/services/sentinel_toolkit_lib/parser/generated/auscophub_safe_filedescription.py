from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AcquisitionTime:
    class Meta:
        name = "ACQUISITION_TIME"

    start_datetime_utc: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )
    stop_datetime_utc: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Centroid:
    class Meta:
        name = "CENTROID"

    longitude: Optional[float] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )
    latitude: Optional[float] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Mode:
    class Meta:
        name = "MODE"

    value: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class OrbitNumbers:
    class Meta:
        name = "ORBIT_NUMBERS"

    relative: Optional[int] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )
    absolute: Optional[int] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Pass:
    class Meta:
        name = "PASS"

    direction: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Polarisation:
    class Meta:
        name = "POLARISATION"

    values: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Satellite:
    class Meta:
        name = "SATELLITE"

    name: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Swath:
    class Meta:
        name = "SWATH"

    values: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class Zipfile:
    class Meta:
        name = "ZIPFILE"

    size_bytes: Optional[int] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )
    md5_local: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )
    md5_esa: Optional[str] = field(
        default=None,
        metadata={
            "type": "Attribute",
            "required": True,
        },
    )


@dataclass
class AuscophubSafeFiledescription:
    class Meta:
        name = "AUSCOPHUB_SAFE_FILEDESCRIPTION"

    identifier: Optional[str] = field(
        default=None,
        metadata={
            "name": "IDENTIFIER",
            "type": "Element",
            "required": True,
        },
    )
    path: Optional[str] = field(
        default=None,
        metadata={
            "name": "PATH",
            "type": "Element",
            "required": True,
        },
    )
    satellite: Optional[Satellite] = field(
        default=None,
        metadata={
            "name": "SATELLITE",
            "type": "Element",
            "required": True,
        },
    )
    instrument: Optional[str] = field(
        default=None,
        metadata={
            "name": "INSTRUMENT",
            "type": "Element",
            "required": True,
        },
    )
    product_type: Optional[str] = field(
        default=None,
        metadata={
            "name": "PRODUCT_TYPE",
            "type": "Element",
            "required": True,
        },
    )
    processing_level: Optional[str] = field(
        default=None,
        metadata={
            "name": "PROCESSING_LEVEL",
            "type": "Element",
            "required": True,
        },
    )
    centroid: Optional[Centroid] = field(
        default=None,
        metadata={
            "name": "CENTROID",
            "type": "Element",
            "required": True,
        },
    )
    esa_tileoutline_footprint_wkt: Optional[str] = field(
        default=None,
        metadata={
            "name": "ESA_TILEOUTLINE_FOOTPRINT_WKT",
            "type": "Element",
            "required": True,
        },
    )
    acquisition_time: Optional[AcquisitionTime] = field(
        default=None,
        metadata={
            "name": "ACQUISITION_TIME",
            "type": "Element",
            "required": True,
        },
    )
    polarisation: Optional[Polarisation] = field(
        default=None,
        metadata={
            "name": "POLARISATION",
            "type": "Element",
            "required": True,
        },
    )
    swath: Optional[Swath] = field(
        default=None,
        metadata={
            "name": "SWATH",
            "type": "Element",
            "required": True,
        },
    )
    mode: Optional[Mode] = field(
        default=None,
        metadata={
            "name": "MODE",
            "type": "Element",
            "required": True,
        },
    )
    orbit_numbers: Optional[OrbitNumbers] = field(
        default=None,
        metadata={
            "name": "ORBIT_NUMBERS",
            "type": "Element",
            "required": True,
        },
    )
    pass_value: Optional[Pass] = field(
        default=None,
        metadata={
            "name": "PASS",
            "type": "Element",
            "required": True,
        },
    )
    zipfile: Optional[Zipfile] = field(
        default=None,
        metadata={
            "name": "ZIPFILE",
            "type": "Element",
            "required": True,
        },
    )
