"""Draws photos/climb-speed.png. Needs numpy and matplotlib."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

t, height = np.loadtxt("takeoff-barometer.csv", delimiter=",", skiprows=1).T
gps_t, gps_climb = np.loadtxt("takeoff-gps.csv", delimiter=",", skiprows=1).T

# First try: how much the height changed since the last reading.
simple = np.diff(height) / np.diff(t)

# What the ground station does: slope of a line through the last 0.6 s.
line = []
for now in t[6:]:
    last = (t <= now) & (t >= now - 0.6)
    line.append(np.polyfit(t[last], height[last], 1)[0])

def error(time, climb):
    ok = time >= 0
    return np.sqrt(np.mean((climb[ok] - np.interp(time[ok], gps_t, gps_climb)) ** 2))

print(f"typical error: {error(t[1:], simple):.2f} and {error(t[6:], np.array(line)):.2f} m/s")

plt.rcParams.update({"font.family": "serif", "font.size": 10})
fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=170)
ax.plot(t[1:], simple, "-", lw=0.9, color="0.6", label="from one reading to the next")
ax.plot(t[6:], line, "-", lw=1.8, color="tab:blue", label="line through the last 0.6 s")
ax.plot(gps_t, gps_climb, "--", lw=1.5, color="tab:red", label="GPS, to compare")
ax.set_xlabel("time (s)")
ax.set_ylabel("climb speed (m/s)")
ax.set_xlim(0, 16)
ax.set_ylim(-5, 9)
ax.minorticks_on()
ax.grid(True, which="major", color="0.75", lw=0.7)
ax.grid(True, which="minor", color="0.9", lw=0.4)
ax.legend(loc="upper right", fancybox=False, edgecolor="k", framealpha=1)
ax.set_title("Climb speed worked out from air pressure", fontsize=10)
fig.tight_layout()
fig.savefig("../photos/climb-speed.png")
