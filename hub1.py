# HUB 1 - Seguidor de linha + deteccao de verde (sensor D)
# Ao ver verde: mostra "V" na propria tela e envia SINAL_VERDE ao Hub 2.
from hub import port, light_matrix, light
import runloop
import motor_pair
import color_sensor
import color

from spikecomm import Peripheral

# CONFIGURACAO
motor_force = -300
kp = 1.6
ki = 0.01
kd = 0.1
direcao = 1  # mude para -1 se precisar inverter o sentido da curva

estado = "Seguidor_De_Linha"
softlock = False
erro_anterior = 0
integral = 0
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
    global erro_anterior, integral

    erro = sensorA - sensorB
    integral = max(-500, min(500, integral + erro))

    proporcional = erro * kp
    termo_integral = ki * integral
    derivada = kd * (erro - erro_anterior)

    correcao = proporcional + termo_integral + derivada
    erro_anterior = erro

    return correcao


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
            # Mostra na tela do proprio hub
            light_matrix.write("V")
            light.color(light.POWER, color.GREEN)

            # Envia o sinal ao Hub 2 (uma vez por deteccao)
            if not verde_enviado:
                verde_enviado = True
                print("VERDE DETECTADO!")
                if bluetooth.is_connected:
                    bluetooth.send("SINAL_VERDE")
                    print("SINAL VERDE ENVIADO!")
                else:
                    print("Hub 2 nao conectado")
        else:
            verde_enviado = False
            light_matrix.write("-")
            light.color(light.POWER, color.WHITE)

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
                int(round(correcao * direcao)),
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