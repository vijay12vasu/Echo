import psutil


def get_battery():

    battery = psutil.sensors_battery()

    if battery is None:

        return {

            "percent": None,
            "charging": False

        }

    return {

        "percent": battery.percent,
        "charging": battery.power_plugged

    }