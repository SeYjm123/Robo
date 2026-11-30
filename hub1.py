
from hub import port, motion_sensor
import runloop
import motor_pair
import color_sensor
import color

from spikecomm import Peripheral

# CONFIGURACAO
motor_force = -300
kp = 1.6
ki = 1.8
kd = 0.1

estado = "Seguidor_De_Linha"
softlock = False
erro_anterior = 0
verde_enviado = False

# MOTORES
motor_pair.pair(motor_pair.PAIR_1, port.E, port.F)

# BLUETOOTH
bluetooth = Peripheral("HubA", verbose=True)
bluetooth.advertise()

def receber(msg):
    global softlock

    print("Hub 1 recebeu:", msg)

    if msg == "PARAR":
        softlock = True
    elif msg == "INICIAR":
        softlock = False

bluetooth.listen(receber)

# PID
def pid(sensorA, sensorB):
    global erro_anterior

    erro = sensorA - sensorB

    proporcional = erro * kp
    integral = ki * erro
    derivada = kd * (erro - erro_anterior)

    correcao = proporcional + integral + derivada
    erro_anterior = erro

    return -correcao

# PROGRAMA PRINCIPAL
async def main():
    global softlock, verde_enviado

    while True:

        # SENSOR DE LINHA
        sensorA = color_sensor.reflection(port.A)
        sensorB = color_sensor.reflection(port.B)

        # SENSOR D - VERDE
        corD = color_sensor.color(port.D)

        if corD == color.GREEN:
            if not verde_enviado:
                bluetooth.send("SINAL_VERDE")
                print("SINAL VERDE ENVIADO!")
                verde_enviado = True
        else:
            verde_enviado = False

        # PARADA REMOTA
        if softlock:
            motor_pair.stop(motor_pair.PAIR_1)
            await runloop.sleep_ms(20)
            continue

        # SEGUIDOR DE LINHA
        if estado == "Seguidor_De_Linha":
            correcao = pid(sensorA, sensorB)
            correcao = max(-100, min(100, correcao))

            motor_pair.move(
                motor_pair.PAIR_1,
                int(round(correcao)),
                velocity=motor_force
            )

        # LINHA VERMELHA
        if (
            color_sensor.color(port.A) == color.RED
            or color_sensor.color(port.B) == color.RED
        ):
            motor_pair.stop(motor_pair.PAIR_1)
            print("Linha Vermelha")
            return

        await runloop.sleep_ms(20)

runloop.run(main())
