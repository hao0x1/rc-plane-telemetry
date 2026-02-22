import math

class ComplementaryFilter:
    def __init__(self, alpha=0.98):
        self.alpha = alpha
        self.roll = 0.0
        self.pitch = 0.0
        self.dt = 0.0

    def update(self, ax, ay, az, gx, gy, gz, dt):
        """
        Update the filter state with new sensor data.
        :param ax, ay, az: Raw accelerometer data (int16)
        :param gx, gy, gz: Raw gyroscope data (int16)
        :param dt: Time delta in seconds
        :return: (roll, pitch) in degrees
        """
        # Constants
        ACCEL_SCALE = 16384.0
        GYRO_SCALE = 131.0
        RAD_TO_DEG = 180.0 / math.pi
        
        # Convert raw to units
        ax_g = ax / ACCEL_SCALE
        ay_g = ay / ACCEL_SCALE
        az_g = az / ACCEL_SCALE
        
        gx_dps = gx / GYRO_SCALE
        gy_dps = gy / GYRO_SCALE
        gz_dps = gz / GYRO_SCALE
        
        self.dt = dt

        # Calculate accelerometer angles
        # Roll: Rotation around X-axis
        # Pitch: Rotation around Y-axis
        
        # Roll from accelerometer
        # atan2(ay, az)
        acc_roll = math.atan2(ay_g, az_g) * RAD_TO_DEG
        
        # Pitch from accelerometer
        # atan2(-ax, sqrt(ay^2 + az^2))
        acc_pitch = math.atan2(-ax_g, math.sqrt(ay_g**2 + az_g**2)) * RAD_TO_DEG
        
        # Complementary Filter
        # roll = 0.98 * (roll + gyro_x * dt) + 0.02 * acc_roll
        # pitch = 0.98 * (pitch + gyro_y * dt) + 0.02 * acc_pitch
        
        # Note: Gyro axes might need to be swapped/inverted depending on mounting.
        # Assuming standard mounting where gx affects roll, gy affects pitch.
        # If the sensor is mounted such that X axis points forward (pitch), Y axis points right (roll).
        # Let's stick to the prompt's formula: 
        # rollDeg  = 0.98*(rollDeg  + gxdps*dt) + 0.02*roll_acc
        # pitchDeg = 0.98*(pitchDeg + gydps*dt) + 0.02*pitch_acc
        
        self.roll = self.alpha * (self.roll + gx_dps * dt) + (1 - self.alpha) * acc_roll
        self.pitch = self.alpha * (self.pitch + gy_dps * dt) + (1 - self.alpha) * acc_pitch
        
        return self.roll, self.pitch
