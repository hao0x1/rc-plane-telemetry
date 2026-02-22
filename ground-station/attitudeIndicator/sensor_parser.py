"""
sensor_parser.py — Parse 12-field CSV from ESP32 (MPU6050 + MS5611)

Data format: ax,ay,az,gx,gy,gz,D1,D2,pressurePa,temp_centiC,altitude_cm,dt_ms
"""

import math
from dataclasses import dataclass, field
from typing import Optional


# MPU6050 scale factors (±2g, ±250°/s defaults)
ACCEL_SCALE = 16384.0   # LSB/g
GYRO_SCALE = 131.0      # LSB/(°/s)


@dataclass
class SensorData:
    """Parsed and converted sensor readings from one CSV line."""
    
    # Attitude (degrees) from BNO055 fusion
    heading_deg: float = 0.0
    roll_deg: float = 0.0
    pitch_deg: float = 0.0

    # Gyroscope rates (rad/s to processed dps)
    gx_dps: float = 0.0
    gy_dps: float = 0.0
    gz_dps: float = 0.0

    # Linear Acceleration (m/s^2 to g estimate without gravity drift)
    linx_mps2: float = 0.0
    liny_mps2: float = 0.0
    linz_mps2: float = 0.0

    # Approximated G-Forces from linear accel
    ax_g: float = 0.0
    ay_g: float = 0.0
    az_g: float = 0.0

    # Barometer
    pressure_pa: float = 0.0
    pressure_hpa: float = 0.0
    temperature_c: float = 0.0
    altitude_m: float = 0.0

    # Timing
    dt_ms: int = 10
    dt_s: float = 0.01

    # BNO055 Calibration details
    sys_cal: int = 0
    gyro_cal: int = 0
    accel_cal: int = 0
    mag_cal: int = 0

    # Legacy raw values (used inside sidebars/fallbacks)
    ax_raw: int = 0
    ay_raw: int = 0
    az_raw: int = 0
    gx_raw: int = 0
    gy_raw: int = 0
    gz_raw: int = 0

    # Validity
    valid: bool = True


def parse_line(text: str) -> Optional[SensorData]:
    """
    Parse one CSV line from the ESP32 (BNO055 + MS5611).

    Expected format (17 fields):
        heading,roll,pitch, gx,gy,gz, linx,liny,linz, p_Pa,t_cC,alt_cm, sys,gcal,acal,mcal, dt_ms

    Returns SensorData on success, None on malformed input.
    """
    try:
        text = text.strip()
        if not text:
            return None

        parts = text.split(',')

        # Standard 17-field format from updated ESP32 firmware
        if len(parts) != 17:
            return None

        heading_deg = float(parts[0])
        roll_deg = float(parts[1])
        pitch_deg = float(parts[2])
        gx_rad = float(parts[3])
        gy_rad = float(parts[4])
        gz_rad = float(parts[5])
        linx = float(parts[6])
        liny = float(parts[7])
        linz = float(parts[8])

        pressure_pa = int(parts[9])
        temp_centi_c = int(parts[10])
        altitude_cm = int(parts[11])

        sys_cal = int(parts[12])
        gyro_cal = int(parts[13])
        accel_cal = int(parts[14])
        mag_cal = int(parts[15])
        dt_ms = int(parts[16])

        # Convert to engineering units
        dt_s = dt_ms / 1000.0
        if dt_s <= 0:
            dt_s = 0.01  # Fallback

        # rad/s to deg/s
        gx_dps = gx_rad * (180.0 / math.pi)
        gy_dps = gy_rad * (180.0 / math.pi)
        gz_dps = gz_rad * (180.0 / math.pi)

        # Approximate m/s^2 -> g
        ax_g = linx / 9.80665
        ay_g = liny / 9.80665
        az_g = linz / 9.80665

        return SensorData(
            heading_deg=heading_deg,
            roll_deg=roll_deg,
            pitch_deg=pitch_deg,
            
            gx_dps=gx_dps,
            gy_dps=gy_dps,
            gz_dps=gz_dps,

            linx_mps2=linx,
            liny_mps2=liny,
            linz_mps2=linz,
            
            ax_g=ax_g,
            ay_g=ay_g,
            az_g=az_g,

            pressure_pa=float(pressure_pa),
            pressure_hpa=pressure_pa / 100.0,
            temperature_c=temp_centi_c / 100.0,
            altitude_m=altitude_cm / 100.0,
            
            sys_cal=sys_cal,
            gyro_cal=gyro_cal,
            accel_cal=accel_cal,
            mag_cal=mag_cal,
            
            dt_s=dt_s,
            dt_ms=dt_ms,

            # Legacy zero-fills
            ax_raw=0, ay_raw=0, az_raw=0,
            gx_raw=0, gy_raw=0, gz_raw=0,

            valid=True,
        )

    except (ValueError, IndexError):
        return None
