from datetime import date, timedelta
from collections import defaultdict

def calcular_kpis_y_consejos(actividades, hoy=None):
    """
    Recibe una lista de objetos Actividades (de SQLAlchemy)
    y devuelve un diccionario con KPIs, desgloses y consejos automáticos.
    """
    if hoy is None:
        hoy = date.today()

    total = len(actividades)
    if total == 0:
        return {
            'total': 0,
            'cumplimiento': 0.0,
            'tasa_suspension': 0.0,
            'vencidas': 0,
            'beneficiarios_total': 0,
            'promedio_benef': 0.0,
            'por_sede': [],
            'por_programa': [],
            'consejos': ['No hay actividades registradas en este periodo para generar análisis.']
        }

    realizadas = [a for a in actividades if a.estado == 'Realizada']
    programadas = [a for a in actividades if a.estado == 'Programada']
    suspendidas = [a for a in actividades if a.estado == 'Suspendida']
    vencidas = [a for a in programadas if a.fecha_actividad and a.fecha_actividad < hoy]

    benef_total = sum((a.cantidad_beneficiarios or 0) for a in realizadas)
    cumplimiento = round((len(realizadas) / total) * 100, 1)
    tasa_suspension = round((len(suspendidas) / total) * 100, 1)
    promedio_benef = round(benef_total / len(realizadas), 1) if realizadas else 0.0

    # Desglose por sede
    sedes_map = defaultdict(lambda: {'total': 0, 'realizadas': 0, 'suspendidas': 0, 'vencidas': 0, 'benef': 0})
    # Desglose por programa
    prog_map = defaultdict(lambda: {'total': 0, 'realizadas': 0, 'suspendidas': 0, 'benef': 0})

    for a in actividades:
        sede = (a.sede or 'Sin sede asignada').strip()
        prog = (a.programa_gestion or 'Sin programa').strip()

        sedes_map[sede]['total'] += 1
        prog_map[prog]['total'] += 1

        if a.estado == 'Realizada':
            sedes_map[sede]['realizadas'] += 1
            sedes_map[sede]['benef'] += (a.cantidad_beneficiarios or 0)
            prog_map[prog]['realizadas'] += 1
            prog_map[prog]['benef'] += (a.cantidad_beneficiarios or 0)
        elif a.estado == 'Suspendida':
            sedes_map[sede]['suspendidas'] += 1
            prog_map[prog]['suspendidas'] += 1
        elif a.estado == 'Programada' and a.fecha_actividad and a.fecha_actividad < hoy:
            sedes_map[sede]['vencidas'] += 1

    por_sede = []
    for sede, d in sedes_map.items():
        cump = round((d['realizadas'] / d['total']) * 100, 1) if d['total'] else 0.0
        por_sede.append({'sede': sede, 'cumplimiento': cump, **d})
    por_sede.sort(key=lambda x: x['cumplimiento'], reverse=True)

    por_programa = []
    for prog, d in prog_map.items():
        cump = round((d['realizadas'] / d['total']) * 100, 1) if d['total'] else 0.0
        por_programa.append({'programa': prog, 'cumplimiento': cump, **d})
    por_programa.sort(key=lambda x: x['total'], reverse=True)

    # --- MOTOR DE CONSEJOS AUTOMÁTICOS ---
    consejos = []

    if cumplimiento >= 85:
        consejos.append(f"Buen ritmo de ejecución: el cumplimiento global está en {cumplimiento}% ({len(realizadas)} de {total} actividades realizadas).")
    elif cumplimiento >= 60:
        consejos.append(f"Cumplimiento moderado ({cumplimiento}%). Conviene revisar las actividades programadas para cerrar la brecha antes del corte del periodo.")
    else:
        consejos.append(f"Alerta de ejecución: el cumplimiento global es bajo ({cumplimiento}%). Prioriza el cierre o reprogramación de actividades pendientes.")

    if len(vencidas) > 0:
        consejos.append(f"Hay {len(vencidas)} actividad(es) programada(s) con fecha vencida sin actualizar estado. Pide a los coordinadores marcarlas como 'Realizada' o 'Suspendida' para no distorsionar los indicadores.")

    if tasa_suspension > 10:
        consejos.append(f"La tasa de suspensión está alta ({tasa_suspension}%). Revisa el campo 'observaciones' de las suspendidas para identificar causas recurrentes (logística, clima, recursos).")

    # Detectar sede rezagada
    if len(por_sede) >= 2:
        rezagada = por_sede[-1]
        if rezagada['cumplimiento'] < 60 and rezagada['total'] >= 2:
            consejos.append(f"Foco de atención en {rezagada['sede']}: tiene el cumplimiento más bajo ({rezagada['cumplimiento']}%, con {rezagada['vencidas']} vencida(s)).")

    # Detectar anomalía simple en beneficiarios (posible error de tipeo)
    benef_vals = [a.cantidad_beneficiarios or 0 for a in realizadas if (a.cantidad_beneficiarios or 0) > 0]
    if len(benef_vals) >= 4:
        prom = sum(benef_vals) / len(benef_vals)
        outliers = [a for a in realizadas if (a.cantidad_beneficiarios or 0) > prom * 4]
        if outliers:
            consejos.append(f"Se detectaron {len(outliers)} actividad(es) con beneficiarios muy por encima del promedio ({int(prom)}). Verifica que no haya un error de carga antes de emitir el informe consolidado.")

    return {
        'total': total,
        'realizadas': len(realizadas),
        'programadas': len(programadas),
        'suspendidas': len(suspendidas),
        'vencidas': len(vencidas),
        'cumplimiento': cumplimiento,
        'tasa_suspension': tasa_suspension,
        'beneficiarios_total': benef_total,
        'promedio_benef': promedio_benef,
        'por_sede': por_sede,
        'por_programa': por_programa,
        'consejos': consejos,
    }