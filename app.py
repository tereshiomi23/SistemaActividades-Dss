import os
from datetime import datetime, date, timedelta
import re
from flask import Flask, render_template, request, redirect, url_for, flash, session, Response, send_from_directory
import zipfile
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from indicadores import calcular_kpis_y_consejos

app = Flask(__name__, instance_relative_config=True)
app.secret_key = os.environ.get('SECRET_KEY', 'pequiven_sistema_seguro_2026')

# --- CONFIGURACION ---
try:
    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(os.path.join('static', 'uploads'), exist_ok=True)
except OSError:
    pass

def get_database_uri():
    uri = os.environ.get('DATABASE_URL', '')
    if uri:
        # Render/Heroku style postgres:// -> postgresql://
        if uri.startswith('postgres://'):
            uri = uri.replace('postgres://', 'postgresql://', 1)
        return uri
    return 'sqlite:///' + os.path.join(app.instance_path, 'gestion_actividades.db')

app.config['UPLOAD_FOLDER'] = os.path.join('static', 'uploads')
app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
app.config['SQLALCHEMY_DATABASE_URI'] = get_database_uri()
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB (informes PPT pueden ser grandes)

db = SQLAlchemy(app)

# --- PROGRAMAS Y ACTIVIDADES (EDITAR AQUI) ---
# Configurado según los HTML actuales. Si hay más programas, agrégalos aquí.
PROGRAMAS_ACTIVIDADES = {
    "Pequiven va a la escuela": [
        "Pequiven va a la escuela",
    ],
    "Pequivoluntades": [
        "Pequivoluntades",
    ],
    "Fort. de la Gest. Comunitario": [
        "Ayuda Médica",
        "Ayuda Social",
        "Ayuda Técnica",
        "Actividades Comunitarias",
        "Inspecciones Técnicas",
        "Reuniones Intersectoriales",
    ],
}

ESTADOS = ["Programada", "Realizada", "Suspendida"]

# Sedes / complejos para informes
SEDES = [
    "Sede Corporativa (Valencia)",
    "CPAC (Maracaibo)",
    "CPJA (Oriente)",
    "CPHC (Morón)",
    "Consolidado (Todos)",
]
TIPOS_INFORME = ["Informe de sede/complejo", "Informe consolidado"]
INFORMES_FOLDER = os.path.join(os.path.dirname(__file__), 'informes sede')
os.makedirs(INFORMES_FOLDER, exist_ok=True)
REPORTES_COORD_FOLDER = os.path.join(INFORMES_FOLDER, 'reportes_coordinaciones')
os.makedirs(REPORTES_COORD_FOLDER, exist_ok=True)

# --- MODELOS ---

class Usuarios(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre_usuario = db.Column(db.String(50), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    rol = db.Column(db.String(20), default='coordinador')  # administrador, gerente, coordinador
    nombre_completo = db.Column(db.String(120), nullable=True)

class Actividades(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    fecha_actividad = db.Column(db.Date, nullable=False)
    programa_gestion = db.Column(db.String(100), nullable=False)
    tipo_actividad = db.Column(db.String(100), nullable=False)
    nombre_institucion = db.Column(db.String(200), nullable=False)
    descripcion_actividad = db.Column(db.Text, nullable=False)
    personal_asistio = db.Column(db.Text, nullable=False)
    direccion = db.Column(db.Text, nullable=False)
    sede = db.Column(db.String(120), nullable=True)  # sede/complejo
    cantidad_beneficiarios = db.Column(db.Integer, default=0)
    recursos_entregados = db.Column(db.Text, nullable=True)
    estado = db.Column(db.String(30), default='Programada')  # Programada, Realizada, Suspendida
    observaciones = db.Column(db.Text, nullable=True)
    foto1 = db.Column(db.String(255), nullable=True)
    foto2 = db.Column(db.String(255), nullable=True)
    foto3 = db.Column(db.String(255), nullable=True)
    creado_en = db.Column(db.DateTime, default=datetime.utcnow)

    usuario = db.relationship('Usuarios', backref='actividades')


class InformesMensuales(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    mes = db.Column(db.Integer, nullable=False)
    anio = db.Column(db.Integer, nullable=False)
    sede = db.Column(db.String(120), nullable=False)
    tipo = db.Column(db.String(60), nullable=False, default='Informe de sede/complejo')
    titulo = db.Column(db.String(200), nullable=True)
    nombre_archivo = db.Column(db.String(255), nullable=False)
    nombre_original = db.Column(db.String(255), nullable=True)
    observaciones = db.Column(db.Text, nullable=True)
    creado_en = db.Column(db.DateTime, default=datetime.utcnow)

    usuario = db.relationship('Usuarios', backref='informes')


class ReportesCoordinacion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    mes = db.Column(db.Integer, nullable=False)
    anio = db.Column(db.Integer, nullable=False)
    sede = db.Column(db.String(120), nullable=False)
    coordinacion = db.Column(db.String(150), nullable=False)
    responsable = db.Column(db.String(150), nullable=True)
    nombre_archivo = db.Column(db.String(255), nullable=False)
    nombre_original = db.Column(db.String(255), nullable=True)
    observaciones = db.Column(db.Text, nullable=True)
    creado_en = db.Column(db.DateTime, default=datetime.utcnow)

    usuario = db.relationship('Usuarios', backref='reportes_coordinacion')

# --- HELPERS ---

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[-1].lower() in app.config['ALLOWED_EXTENSIONS']

def login_required():
    return 'user_id' in session

def rol_actual():
    return session.get('rol', '')

def es_admin():
    return rol_actual() in ['administrador', 'admin']

def es_gerente():
    return rol_actual() == 'gerente'

def es_coord_general():
    return rol_actual() == 'coordinador_general'

def es_coordinador():
    return rol_actual() in ['coordinador', 'coordinador_general', 'planificador']

def puede_ver_todo():
    return es_admin() or es_gerente()

def puede_ver_actividades():
    # admin, gerente y coordinadores ven actividades
    return es_admin() or es_gerente() or es_coordinador()

def puede_subir_informes():
    # quien puede subir informes mensuales por sede/consolidados (ajustable)
    return es_admin() or es_coord_general() or rol_actual() == 'planificador'

def puede_ver_consolidados():
    # admin, gerente y un coordinador (coordinador1) ven consolidados/informes mensuales por sede
    return es_admin() or es_gerente() or es_coord_general()

def puede_ver_informes_todos():
    return puede_ver_consolidados()

def puede_ver_reportes_coord():
    # coordinadores y admin ven reportes por coordinación; gerente NO
    return es_admin() or es_coordinador()

def puede_subir_reportes_coord():
    return es_admin() or es_coordinador()

def puede_ver_todos_reportes_coord():
    # admin y un coordinador (coordinador1) ven reportes de todos; otros solo los suyos
    return es_admin() or es_coord_general()


def rango_periodo(anio, periodo, valor):
    # valor: mes(1-12), trimestre(1-4), semestre(1-2), anual(1)
    anio = int(anio)
    valor = int(valor)
    if periodo == 'mes':
        desde = date(anio, valor, 1)
        hasta = date(anio + (1 if valor == 12 else 0), 1 if valor == 12 else valor + 1, 1) - timedelta(days=1)
        etiqueta = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'][valor-1] + f' {anio}'
    elif periodo == 'trimestre':
        m1 = (valor - 1) * 3 + 1
        m2 = m1 + 2
        desde = date(anio, m1, 1)
        hasta = date(anio + (1 if m2 == 12 else 0), 1 if m2 == 12 else m2 + 1, 1) - timedelta(days=1)
        etiqueta = f'Trimestre {valor} ({anio})'
    elif periodo == 'semestre':
        m1 = 1 if valor == 1 else 7
        m2 = 6 if valor == 1 else 12
        desde = date(anio, m1, 1)
        hasta = date(anio, 12, 31) if m2 == 12 else date(anio, 7, 1) - timedelta(days=1)
        etiqueta = f'Semestre {valor} ({anio})'
    else:  # anual
        desde = date(anio, 1, 1)
        hasta = date(anio, 12, 31)
        etiqueta = f'Anual {anio}'
    return desde, hasta, etiqueta

def inicio_semana(d):
    # Lunes como inicio
    return d - timedelta(days=d.weekday())

def fin_semana(d):
    return inicio_semana(d) + timedelta(days=6)

def parse_fecha(value):
    return datetime.strptime(value, '%Y-%m-%d').date()

def guardar_fotos(files):
    nombres = []
    for i in range(1, 4):
        f = files.get(f'foto{i}')
        if f and f.filename and allowed_file(f.filename):
            ext = f.filename.rsplit('.', 1)[-1].lower()
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            filename = secure_filename(f"{timestamp}_{i}.{ext}")
            f.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            nombres.append(filename)
        else:
            nombres.append(None)
    return nombres

def asegurar_columnas():
    """Migracion simple para SQLite: agrega columnas nuevas si faltan."""
    if not app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
        return
    db_path = app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', '', 1)
    if not os.path.exists(db_path):
        return
    import sqlite3
    con = sqlite3.connect(db_path)
    cur = con.cursor()

    # actividades
    cur.execute("PRAGMA table_info(actividades)")
    cols = {r[1] for r in cur.fetchall()}
    alteraciones = []
    if 'recursos_entregados' not in cols:
        alteraciones.append("ALTER TABLE actividades ADD COLUMN recursos_entregados TEXT")
    if 'estado' not in cols:
        alteraciones.append("ALTER TABLE actividades ADD COLUMN estado VARCHAR(30) DEFAULT 'Programada'")
    if 'observaciones' not in cols:
        alteraciones.append("ALTER TABLE actividades ADD COLUMN observaciones TEXT")
    if 'creado_en' not in cols:
        alteraciones.append("ALTER TABLE actividades ADD COLUMN creado_en DATETIME")
    for sql in alteraciones:
        cur.execute(sql)
    # normalizar estados viejos
    if cols:  # tabla existe
        cur.execute("UPDATE actividades SET estado='Realizada' WHERE estado IS NULL OR estado=''")

    # sede en actividades
    if 'sede' not in cols:
        cur.execute("ALTER TABLE actividades ADD COLUMN sede VARCHAR(120)")

    # usuarios
    cur.execute("PRAGMA table_info(usuarios)")
    cols_u = {r[1] for r in cur.fetchall()}
    if cols_u and 'nombre_completo' not in cols_u:
        cur.execute("ALTER TABLE usuarios ADD COLUMN nombre_completo VARCHAR(120)")

    con.commit()
    con.close()

def seed_usuarios():
    if not Usuarios.query.filter_by(nombre_usuario='admin').first():
        db.session.add(Usuarios(
            nombre_usuario='admin',
            password=generate_password_hash('admin123'),
            rol='administrador',
            nombre_completo='Administrador'
        ))
    if not Usuarios.query.filter_by(nombre_usuario='gerente').first():
        db.session.add(Usuarios(
            nombre_usuario='gerente',
            password=generate_password_hash('gerente123'),
            rol='gerente',
            nombre_completo='Gerente de Desarrollo Social'
        ))
    # 4 coordinadores: coordinador1 puede ver todos los informes y reportes de los demás
    seeds = [
        ('coordinador1', 'coord123', 'coordinador_general', 'Coordinador 1 (General)'),
        ('coordinador2', 'coord123', 'coordinador', 'Coordinador 2'),
        ('coordinador3', 'coord123', 'coordinador', 'Coordinador 3'),
        ('coordinador4', 'coord123', 'coordinador', 'Coordinador 4'),
    ]
    for username, pwd, rol, nombre in seeds:
        if not Usuarios.query.filter_by(nombre_usuario=username).first():
            db.session.add(Usuarios(
                nombre_usuario=username,
                password=generate_password_hash(pwd),
                rol=rol,
                nombre_completo=nombre
            ))
    # asegurar rol de coordinador1 si ya existía
    c1 = Usuarios.query.filter_by(nombre_usuario='coordinador1').first()
    if c1 and c1.rol == 'coordinador':
        c1.rol = 'coordinador_general'
        c1.nombre_completo = c1.nombre_completo or 'Coordinador 1 (General)'
    db.session.commit()

# --- RUTAS ---

@app.route('/')
def home():
    if not login_required():
        return redirect(url_for('login'))
    return redirect(url_for('dashboard'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        usuario = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = Usuarios.query.filter_by(nombre_usuario=usuario).first()
        if user and check_password_hash(user.password, password):
            session.clear()
            session['user_id'] = user.id
            session['username'] = user.nombre_usuario
            session['rol'] = user.rol
            session['nombre'] = user.nombre_completo or user.nombre_usuario
            return redirect(url_for('dashboard'))
        flash('Usuario o contraseña incorrectos', 'danger')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/index')
def index():
    if not login_required():
        return redirect(url_for('login'))
    return redirect(url_for('dashboard'))


@app.route('/dashboard')
def dashboard():
    if not login_required():
        return redirect(url_for('login'))

    hoy = date.today()
    ini = inicio_semana(hoy)
    fin = fin_semana(hoy)

    base = Actividades.query
    # gerente/admin ven todo; coordinador ve todo tambien para transparencia (puede cambiarse)
    total = base.count()
    realizadas = base.filter_by(estado='Realizada').count()
    programadas = base.filter_by(estado='Programada').count()
    suspendidas = base.filter_by(estado='Suspendida').count()

    semana_actividades = base.filter(
        Actividades.fecha_actividad >= ini,
        Actividades.fecha_actividad <= fin
    ).order_by(Actividades.fecha_actividad.asc()).all()

    semana_programadas = [a for a in semana_actividades if a.estado == 'Programada']
    semana_realizadas = [a for a in semana_actividades if a.estado == 'Realizada']

    pendientes = base.filter(
        Actividades.estado == 'Programada',
        Actividades.fecha_actividad >= hoy
    ).order_by(Actividades.fecha_actividad.asc()).limit(20).all()

    vencidas = base.filter(
        Actividades.estado == 'Programada',
        Actividades.fecha_actividad < hoy
    ).order_by(Actividades.fecha_actividad.desc()).limit(20).all()

    # Resumen por programa
    resumen_programas = []
    for prog in PROGRAMAS_ACTIVIDADES.keys():
        q = base.filter_by(programa_gestion=prog)
        resumen_programas.append({
            'programa': prog,
            'total': q.count(),
            'realizadas': q.filter_by(estado='Realizada').count(),
            'programadas': q.filter_by(estado='Programada').count(),
        })

    return render_template('dashboard.html',
        hoy=hoy, ini_semana=ini, fin_semana=fin,
        total=total, realizadas=realizadas, programadas=programadas, suspendidas=suspendidas,
        semana_actividades=semana_actividades,
        semana_programadas=semana_programadas,
        semana_realizadas=semana_realizadas,
        pendientes=pendientes,
        vencidas=vencidas,
        resumen_programas=resumen_programas,
    )

@app.route('/registrar', methods=['GET', 'POST'])
def registrar():
    if not login_required():
        return redirect(url_for('login'))

    if request.method == 'POST':
        try:
            nombres_fotos = guardar_fotos(request.files)
            estado = request.form.get('estado', 'Programada')
            if estado not in ESTADOS:
                estado = 'Programada'
            nueva = Actividades(
                usuario_id=session['user_id'],
                fecha_actividad=parse_fecha(request.form['fecha_actividad']),
                programa_gestion=request.form['programa_gestion'],
                tipo_actividad=request.form['tipo_actividad'],
                nombre_institucion=request.form['nombre_institucion'].strip(),
                descripcion_actividad=request.form['descripcion_actividad'].strip(),
                personal_asistio=request.form.get('personal_asistio', '').strip(),
                direccion=request.form['direccion'].strip(),
                sede=request.form.get('sede', '').strip() or None,
                cantidad_beneficiarios=int(request.form.get('cantidad_beneficiarios') or 0),
                recursos_entregados=request.form.get('recursos_entregados', '').strip(),
                estado=estado,
                observaciones=request.form.get('observaciones', '').strip(),
                foto1=nombres_fotos[0],
                foto2=nombres_fotos[1],
                foto3=nombres_fotos[2],
            )
            db.session.add(nueva)
            db.session.commit()
            flash('Actividad guardada con éxito.', 'success')
            return redirect(url_for('dashboard'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error al guardar: {str(e)}', 'danger')

    return render_template('registrar.html',
        programas=PROGRAMAS_ACTIVIDADES,
        estados=ESTADOS,
        sedes=[s for s in SEDES if s != 'Consolidado (Todos)'],
        hoy=date.today().isoformat(),
        actividad=None
    )

@app.route('/actividad/<int:id>/editar', methods=['GET', 'POST'])
def editar_actividad(id):
    if not login_required():
        return redirect(url_for('login'))
    act = Actividades.query.get_or_404(id)

    # coordinador solo edita las suyas; gerente/admin pueden editar todas
    if not puede_ver_todo() and act.usuario_id != session['user_id']:
        flash('No tiene permiso para editar esta actividad.', 'danger')
        return redirect(url_for('consultar'))

    if request.method == 'POST':
        try:
            act.fecha_actividad = parse_fecha(request.form['fecha_actividad'])
            act.programa_gestion = request.form['programa_gestion']
            act.tipo_actividad = request.form['tipo_actividad']
            act.nombre_institucion = request.form['nombre_institucion'].strip()
            act.descripcion_actividad = request.form['descripcion_actividad'].strip()
            act.personal_asistio = request.form.get('personal_asistio', '').strip()
            act.direccion = request.form['direccion'].strip()
            act.sede = request.form.get('sede', '').strip() or None
            act.cantidad_beneficiarios = int(request.form.get('cantidad_beneficiarios') or 0)
            act.recursos_entregados = request.form.get('recursos_entregados', '').strip()
            estado = request.form.get('estado', act.estado)
            act.estado = estado if estado in ESTADOS else act.estado
            act.observaciones = request.form.get('observaciones', '').strip()

            # actualizar fotos solo si suben nuevas
            for i in range(1, 4):
                f = request.files.get(f'foto{i}')
                if f and f.filename and allowed_file(f.filename):
                    ext = f.filename.rsplit('.', 1)[-1].lower()
                    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
                    filename = secure_filename(f"{timestamp}_{i}.{ext}")
                    f.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                    setattr(act, f'foto{i}', filename)

            db.session.commit()
            flash('Actividad actualizada.', 'success')
            return redirect(url_for('consultar'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar: {str(e)}', 'danger')

    return render_template('registrar.html',
        programas=PROGRAMAS_ACTIVIDADES,
        estados=ESTADOS,
        sedes=[s for s in SEDES if s != 'Consolidado (Todos)'],
        hoy=date.today().isoformat(),
        actividad=act
    )

@app.route('/actividad/<int:id>/estado', methods=['POST'])
def cambiar_estado(id):
    if not login_required():
        return redirect(url_for('login'))
    act = Actividades.query.get_or_404(id)
    if not puede_ver_todo() and act.usuario_id != session['user_id']:
        flash('No tiene permiso para modificar esta actividad.', 'danger')
        return redirect(url_for('consultar'))
    nuevo = request.form.get('estado')
    if nuevo in ESTADOS:
        act.estado = nuevo
        db.session.commit()
        flash('Estado actualizado.', 'success')
    return redirect(request.referrer or url_for('consultar'))

@app.route('/actividad/<int:id>/eliminar', methods=['POST'])
def eliminar_actividad(id):
    if not login_required():
        return redirect(url_for('login'))
    if rol_actual() not in ['administrador', 'admin']:
        flash('Solo el administrador puede eliminar registros.', 'danger')
        return redirect(url_for('consultar'))
    act = Actividades.query.get_or_404(id)
    for f in [act.foto1, act.foto2, act.foto3]:
        if f:
            p = os.path.join(app.config['UPLOAD_FOLDER'], f)
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    db.session.delete(act)
    db.session.commit()
    flash('Actividad eliminada.', 'success')
    return redirect(url_for('consultar'))

@app.route('/consultar')
def consultar():
    if not login_required():
        return redirect(url_for('login'))

    programa = request.args.get('programa', '').strip()
    estado = request.args.get('estado', '').strip()
    desde = request.args.get('desde', '').strip()
    hasta = request.args.get('hasta', '').strip()
    semana = request.args.get('semana', '').strip()  # 'actual'

    query = Actividades.query

    if programa:
        query = query.filter(Actividades.programa_gestion == programa)
    if estado:
        query = query.filter(Actividades.estado == estado)
    if semana == 'actual':
        hoy = date.today()
        query = query.filter(Actividades.fecha_actividad >= inicio_semana(hoy),
                             Actividades.fecha_actividad <= fin_semana(hoy))
    if desde:
        try:
            query = query.filter(Actividades.fecha_actividad >= parse_fecha(desde))
        except ValueError:
            pass
    if hasta:
        try:
            query = query.filter(Actividades.fecha_actividad <= parse_fecha(hasta))
        except ValueError:
            pass

    actividades_list = query.order_by(Actividades.fecha_actividad.desc(), Actividades.id.desc()).all()
    return render_template('consultar.html',
        actividades=actividades_list,
        programas=PROGRAMAS_ACTIVIDADES.keys(),
        estados=ESTADOS,
        filtros={'programa': programa, 'estado': estado, 'desde': desde, 'hasta': hasta, 'semana': semana}
    )


@app.route('/reporte-mensual')
def reporte_mensual():
    if not login_required():
        return redirect(url_for('login'))

    hoy = date.today()
    mes = int(request.args.get('mes', hoy.month))
    anio = int(request.args.get('anio', hoy.year))

    # rango del mes
    desde = date(anio, mes, 1)
    if mes == 12:
        hasta = date(anio + 1, 1, 1) - timedelta(days=1)
    else:
        hasta = date(anio, mes + 1, 1) - timedelta(days=1)

    acts = Actividades.query.filter(
        Actividades.fecha_actividad >= desde,
        Actividades.fecha_actividad <= hasta
    ).order_by(Actividades.fecha_actividad.asc()).all()

    # resumen por programa / tipo
    resumen = []
    total_benef = 0
    for prog, tipos in PROGRAMAS_ACTIVIDADES.items():
        items_prog = [a for a in acts if a.programa_gestion == prog]
        if not items_prog and prog.startswith('Programa ') and prog.endswith('(definir)'):
            # ocultar programas placeholder sin datos
            continue
        benef = sum((a.cantidad_beneficiarios or 0) for a in items_prog)
        total_benef += benef
        por_tipo = []
        for t in tipos:
            items_tipo = [a for a in items_prog if a.tipo_actividad == t]
            por_tipo.append({
                'tipo': t,
                'planificadas': len([a for a in items_tipo if a.estado == 'Programada']),
                'realizadas': len([a for a in items_tipo if a.estado == 'Realizada']),
                'suspendidas': len([a for a in items_tipo if a.estado == 'Suspendida']),
                'beneficiarios': sum((a.cantidad_beneficiarios or 0) for a in items_tipo),
            })
        # tipos no listados (datos viejos)
        tipos_conocidos = set(tipos)
        extras = {}
        for a in items_prog:
            if a.tipo_actividad not in tipos_conocidos:
                extras.setdefault(a.tipo_actividad, []).append(a)
        for tname, items_tipo in extras.items():
            por_tipo.append({
                'tipo': tname,
                'planificadas': len([a for a in items_tipo if a.estado == 'Programada']),
                'realizadas': len([a for a in items_tipo if a.estado == 'Realizada']),
                'suspendidas': len([a for a in items_tipo if a.estado == 'Suspendida']),
                'beneficiarios': sum((a.cantidad_beneficiarios or 0) for a in items_tipo),
            })
        resumen.append({
            'programa': prog,
            'total': len(items_prog),
            'realizadas': len([a for a in items_prog if a.estado == 'Realizada']),
            'programadas': len([a for a in items_prog if a.estado == 'Programada']),
            'suspendidas': len([a for a in items_prog if a.estado == 'Suspendida']),
            'beneficiarios': benef,
            'por_tipo': por_tipo,
        })

    # meses disponibles para selector
    meses_nombres = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']

    return render_template('reporte_mensual.html',
        mes=mes, anio=anio, desde=desde, hasta=hasta,
        actividades=acts, resumen=resumen,
        total_actividades=len(acts),
        total_realizadas=len([a for a in acts if a.estado=='Realizada']),
        total_programadas=len([a for a in acts if a.estado=='Programada']),
        total_beneficiarios=total_benef,
        meses_nombres=meses_nombres,
    )


@app.route('/reporte-anual')
def reporte_anual():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_consolidados():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))

    hoy = date.today()
    anio = int(request.args.get('anio', hoy.year))
    desde = date(anio, 1, 1)
    hasta = date(anio, 12, 31)

    acts = Actividades.query.filter(
        Actividades.fecha_actividad >= desde,
        Actividades.fecha_actividad <= hasta
    ).order_by(Actividades.fecha_actividad.asc()).all()

    meses_nombres = ['Ene','Feb','Mar','Abr','May','Jun','Jul','Ago','Sep','Oct','Nov','Dic']
    meses_nombres_full = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']

    def stats(items):
        return {
            'planificadas': len([a for a in items if a.estado == 'Programada']),
            'realizadas': len([a for a in items if a.estado == 'Realizada']),
            'suspendidas': len([a for a in items if a.estado == 'Suspendida']),
            'beneficiarios': sum((a.cantidad_beneficiarios or 0) for a in items),
            'total': len(items),
        }

    # Resumen por programa con desglose mensual
    resumen = []
    for prog, tipos in PROGRAMAS_ACTIVIDADES.items():
        items_prog = [a for a in acts if a.programa_gestion == prog]
        if not items_prog and prog.startswith('Programa ') and prog.endswith('(definir)'):
            continue
        fila = {
            'programa': prog,
            'meses': [],
            'total': stats(items_prog),
            'tipos': []
        }
        for m in range(1, 13):
            items_mes = [a for a in items_prog if a.fecha_actividad.month == m]
            fila['meses'].append(stats(items_mes))
        # detalle por tipo
        tipos_conocidos = set(tipos)
        all_tipos = list(tipos)
        for a in items_prog:
            if a.tipo_actividad not in tipos_conocidos:
                all_tipos.append(a.tipo_actividad)
                tipos_conocidos.add(a.tipo_actividad)
        for tname in all_tipos:
            items_tipo = [a for a in items_prog if a.tipo_actividad == tname]
            tfila = {'tipo': tname, 'meses': [], 'total': stats(items_tipo)}
            for m in range(1, 13):
                items_mes = [a for a in items_tipo if a.fecha_actividad.month == m]
                tfila['meses'].append(stats(items_mes))
            fila['tipos'].append(tfila)
        resumen.append(fila)

    # Totales por mes (todo)
    totales_mes = []
    for m in range(1, 13):
        items_mes = [a for a in acts if a.fecha_actividad.month == m]
        totales_mes.append(stats(items_mes))
    total_general = stats(acts)

    # Lista de años disponibles (desde datos)
    all_dates = db.session.query(Actividades.fecha_actividad).all()
    years_available = sorted({d[0].year for d in all_dates if d[0] is not None})
    if not years_available:
        years_available = [hoy.year]
    if anio not in years_available:
        years_available.append(anio)
        years_available = sorted(set(years_available))

    return render_template('reporte_anual.html',
        anio=anio,
        resumen=resumen,
        totales_mes=totales_mes,
        total_general=total_general,
        meses_nombres=meses_nombres,
        meses_nombres_full=meses_nombres_full,
        years_available=years_available,
    )


@app.route('/exportar-anual.csv')
def exportar_anual_csv():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_consolidados():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))
    hoy = date.today()
    anio = int(request.args.get('anio', hoy.year))
    desde = date(anio, 1, 1)
    hasta = date(anio, 12, 31)
    acts = Actividades.query.filter(
        Actividades.fecha_actividad >= desde,
        Actividades.fecha_actividad <= hasta
    ).order_by(Actividades.fecha_actividad.asc()).all()

    import csv, io
    output = io.StringIO()
    w = csv.writer(output)
    w.writerow(['Fecha','Programa','Tipo actividad','Institucion','Direccion','Descripcion','Beneficiarios','Recursos entregados','Estado','Responsables','Observaciones'])
    for a in acts:
        w.writerow([
            a.fecha_actividad.strftime('%d/%m/%Y') if a.fecha_actividad else '',
            a.programa_gestion or '',
            a.tipo_actividad or '',
            a.nombre_institucion or '',
            a.direccion or '',
            (a.descripcion_actividad or '').replace('\n', ' ').strip(),
            a.cantidad_beneficiarios or 0,
            (a.recursos_entregados or '').replace('\n', ' ').strip(),
            a.estado or '',
            (a.personal_asistio or '').replace('\n', ' ').strip(),
            (a.observaciones or '').replace('\n', ' ').strip(),
        ])
    bom = '\ufeff'  # para Excel
    return Response(bom + output.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename=consolidado_{anio}.csv'})


# ------------------- INFORMES MENSUALES (SECCION APARTE) -------------------

def allowed_informe(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in {'ppt', 'pptx', 'pdf', 'xlsx', 'xls', 'doc', 'docx'}


@app.route('/informes', methods=['GET'])
def informes():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_informes_todos():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))

    mes = request.args.get('mes', '').strip()
    anio = request.args.get('anio', '').strip()
    sede = request.args.get('sede', '').strip()
    tipo = request.args.get('tipo', '').strip()

    query = InformesMensuales.query
    if mes:
        try: query = query.filter(InformesMensuales.mes == int(mes))
        except ValueError: pass
    if anio:
        try: query = query.filter(InformesMensuales.anio == int(anio))
        except ValueError: pass
    if sede:
        query = query.filter(InformesMensuales.sede == sede)
    if tipo:
        query = query.filter(InformesMensuales.tipo == tipo)

    informes_list = query.order_by(InformesMensuales.anio.desc(), InformesMensuales.mes.desc(), InformesMensuales.creado_en.desc()).all()

    # conteo por sede para el periodo filtrado (o todos)
    base = InformesMensuales.query
    if mes:
        try: base = base.filter(InformesMensuales.mes == int(mes))
        except ValueError: pass
    if anio:
        try: base = base.filter(InformesMensuales.anio == int(anio))
        except ValueError: pass
    if tipo:
        base = base.filter(InformesMensuales.tipo == tipo)
    conteo = []
    for s in SEDES:
        c = base.filter(InformesMensuales.sede == s).count()
        conteo.append({'sede': s, 'cantidad': c})
    total_informes = sum(x['cantidad'] for x in conteo)

    meses_nombres = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']
    # años disponibles
    all_years = db.session.query(InformesMensuales.anio).distinct().all()
    years_available = sorted({int(y[0]) for y in all_years if y[0] is not None}, reverse=True)
    current_year = date.today().year
    if current_year not in years_available:
        years_available = [current_year] + years_available

    return render_template('informes.html',
        informes=informes_list,
        sedes=SEDES,
        tipos_informe=TIPOS_INFORME,
        meses_nombres=meses_nombres,
        years_available=years_available,
        filtros={'mes': mes, 'anio': anio, 'sede': sede, 'tipo': tipo},
        conteo=conteo,
        total_informes=total_informes,
        puede_subir=puede_subir_reportes_coord(),
    )


@app.route('/informes/subir', methods=['POST'])
def subir_informe():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_subir_informes():
        flash('No tiene permiso para subir informes.', 'danger')
        return redirect(url_for('dashboard'))

    try:
        archivo = request.files.get('archivo')
        if not archivo or not archivo.filename:
            flash('Debe seleccionar un archivo.', 'danger')
            return redirect(url_for('informes'))
        if not allowed_informe(archivo.filename):
            flash('Formato no permitido. Use PPT, PPTX, PDF, Excel o Word.', 'danger')
            return redirect(url_for('informes'))

        mes = int(request.form['mes'])
        anio = int(request.form['anio'])
        sede = request.form['sede'].strip()
        tipo = request.form.get('tipo', 'Informe de sede/complejo').strip()
        titulo = request.form.get('titulo', '').strip()
        observaciones = request.form.get('observaciones', '').strip()

        if sede not in SEDES:
            flash('Sede inválida.', 'danger')
            return redirect(url_for('informes'))

        ext = archivo.filename.rsplit('.', 1)[1].lower()
        safe_base = secure_filename(os.path.splitext(archivo.filename)[0])[:60] or 'informe'
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"{anio}_{mes:02d}_{safe_base}_{stamp}.{ext}"
        save_path = os.path.join(INFORMES_FOLDER, filename)
        archivo.save(save_path)

        reg = InformesMensuales(
            usuario_id=session['user_id'],
            mes=mes, anio=anio, sede=sede, tipo=tipo,
            titulo=titulo or archivo.filename,
            nombre_archivo=filename,
            nombre_original=archivo.filename,
            observaciones=observaciones,
        )
        db.session.add(reg)
        db.session.commit()
        flash('Informe subido correctamente.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al subir informe: {str(e)}', 'danger')
    return redirect(url_for('informes', mes=request.form.get('mes',''), anio=request.form.get('anio','')))


@app.route('/informes/archivo/<path:filename>')
def descargar_informe(filename):
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_informes_todos():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))
    # seguridad básica: solo servir nombre de archivo
    filename = os.path.basename(filename)
    return send_from_directory(INFORMES_FOLDER, filename, as_attachment=False)


@app.route('/informes/<int:id>/eliminar', methods=['POST'])
def eliminar_informe(id):
    if not login_required():
        return redirect(url_for('login'))
    inf = InformesMensuales.query.get_or_404(id)
    if rol_actual() not in ['administrador', 'admin'] and inf.usuario_id != session.get('user_id'):
        flash('No tiene permiso para eliminar este informe.', 'danger')
        return redirect(url_for('informes'))
    try:
        path = os.path.join(INFORMES_FOLDER, inf.nombre_archivo)
        if os.path.exists(path):
            os.remove(path)
        db.session.delete(inf)
        db.session.commit()
        flash('Informe eliminado.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar: {str(e)}', 'danger')
    return redirect(url_for('informes'))


def _guess_informe_meta(nombre):
    n = nombre.lower()
    meses = {
        'enero':1,'febrero':2,'marzo':3,'abril':4,'mayo':5,'junio':6,
        'julio':7,'agosto':8,'septiembre':9,'setiembre':9,'octubre':10,'noviembre':11,'diciembre':12
    }
    mes = date.today().month
    for k,v in meses.items():
        if k in n:
            mes = v
            break
    anio = date.today().year
    m = re.search(r'(20\d{2})', n)
    if m:
        anio = int(m.group(1))
    sede = 'Sede Corporativa (Valencia)'
    tipo = 'Informe de sede/complejo'
    if 'consolidado' in n:
        sede = 'Consolidado (Todos)'
        tipo = 'Informe consolidado'
    elif 'cpac' in n or 'maracaibo' in n:
        sede = 'CPAC (Maracaibo)'
    elif 'cpja' in n or 'oriente' in n or 'anzoategui' in n or 'anzotegui' in n:
        sede = 'CPJA (Oriente)'
    elif 'cphc' in n or 'moron' in n or 'morón' in n:
        sede = 'CPHC (Morón)'
    elif 'valencia' in n or 'sede corporativa' in n:
        sede = 'Sede Corporativa (Valencia)'
    return mes, anio, sede, tipo


def extraer_resumen_pptx(path):
    # Extrae resumen básico del PPT: total actividades, beneficiarios, programas mencionados.
    data = {
        'archivo': os.path.basename(path),
        'actividades_reportadas': None,
        'beneficiarios': None,
        'programas': [],
        'texto_resumen': ''
    }
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.startswith('ppt/slides/slide') and n.endswith('.xml')]
            def nnum(nm):
                m = re.search(r'slide(\d+)\.xml', nm)
                return int(m.group(1)) if m else 0
            names.sort(key=nnum)
            all_text = []
            for n in names[:20]:
                xml = z.read(n).decode('utf-8', errors='ignore')
                parts = re.findall(r'<a:t[^>]*>([^<]*)</a:t>', xml)
                parts = [p.strip() for p in parts if p and p.strip()]
                all_text.extend(parts)
            joined = ' '.join(all_text)
            joined_low = joined.lower()

            # actividades
            m = re.search(r'se\s+ejecutaron\s+([a-zA-Záéíóúñ\s]+)\s*\((\d+)\)\s*actividades', joined_low)
            if m:
                data['actividades_reportadas'] = int(m.group(2))
            else:
                m2 = re.search(r'(\d+)\s*actividades', joined_low)
                if m2:
                    # avoid catching small wrong numbers
                    n = int(m2.group(1))
                    if 0 < n < 1000:
                        data['actividades_reportadas'] = n

            # beneficiarios (sumar "Impacto Social: N" y "Beneficiarios: N" y "Beneficiado: N")
            benefs = []
            for mm in re.finditer(r'(impacto social|beneficiarios?|beneficiadas?|beneficiados?)\s*[:\-]?\s*(\d+)', joined_low):
                benefs.append(int(mm.group(2)))
            # también "total beneficiados N" en tablas simples
            for mm in re.finditer(r'total\s+beneficiados?\s+(\d+)', joined_low):
                benefs.append(int(mm.group(1)))
            if benefs:
                # evitar doble conteo obvio usando max cuando hay totales grandes + parciales
                # heurística: si hay un valor mucho mayor cercano a suma, usar suma; si no, usar suma de valores moderados
                data['beneficiarios'] = sum(benefs)

            # programas/actividades mencionadas
            claves = [
                'Pequiven va a la Escuela', 'Pequivoluntades', 'Petroquímica Verde',
                'Encuentros Comunitarios', 'Relaciones Institucionales', 'Reuniones Intersectoriales',
                'Inspecciones Técnicas', 'Emprende con Pequiven', 'Actividad Extraordinaria'
            ]
            encontrados = []
            for c in claves:
                if c.lower() in joined_low:
                    encontrados.append(c)
            data['programas'] = encontrados
            data['texto_resumen'] = ' | '.join(all_text[:40])[:800]
    except Exception as e:
        data['texto_resumen'] = f'No se pudo leer PPT: {e}'
    return data


@app.route('/informes/importar', methods=['GET', 'POST'])
def importar_informes():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_subir_informes():
        flash('No tiene permiso para importar informes.', 'danger')
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        nombre = request.form.get('nombre_archivo','').strip()
        # seguridad: solo nombre base y debe existir en carpeta
        nombre = os.path.basename(nombre)
        ruta = os.path.join(INFORMES_FOLDER, nombre)
        if not nombre or not os.path.exists(ruta) or os.path.isdir(ruta):
            flash('Archivo no válido.', 'danger')
            return redirect(url_for('informes/importar'))
        # evitar duplicados
        ya = InformesMensuales.query.filter(
            (InformesMensuales.nombre_archivo == nombre) | (InformesMensuales.nombre_original == nombre)
        ).first()
        if ya:
            flash('Ese archivo ya fue registrado.', 'danger')
            return redirect(url_for('informes/importar'))
        try:
            mes = int(request.form['mes'])
            anio = int(request.form['anio'])
            sede = request.form['sede'].strip()
            tipo = request.form.get('tipo','Informe de sede/complejo').strip()
            titulo = request.form.get('titulo','').strip() or nombre
            observaciones = request.form.get('observaciones','').strip()
            reg = InformesMensuales(
                usuario_id=session['user_id'],
                mes=mes, anio=anio, sede=sede, tipo=tipo,
                titulo=titulo,
                nombre_archivo=nombre,
                nombre_original=nombre,
                observaciones=observaciones,
            )
            db.session.add(reg)
            db.session.commit()
            flash(f'Informe registrado: {nombre}', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error al importar: {str(e)}', 'danger')
        return redirect(url_for('informes/importar'))

    # GET: listar archivos en carpeta no registrados
    registrados = set()
    for r in InformesMensuales.query.with_entities(InformesMensuales.nombre_archivo, InformesMensuales.nombre_original).all():
        if r[0]: registrados.add(r[0])
        if r[1]: registrados.add(r[1])
    archivos = []
    for name in os.listdir(INFORMES_FOLDER):
        full = os.path.join(INFORMES_FOLDER, name)
        if os.path.isdir(full):
            continue
        if name in registrados:
            continue
        if not allowed_informe(name):
            continue
        mes, anio, sede, tipo = _guess_informe_meta(name)
        archivos.append({
            'nombre': name,
            'mes': mes, 'anio': anio, 'sede': sede, 'tipo': tipo,
            'titulo': os.path.splitext(name)[0]
        })
    archivos.sort(key=lambda x: (x['anio'], x['mes'], x['nombre']))
    meses_nombres = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']
    return render_template('importar_informes.html',
        archivos=archivos,
        sedes=SEDES,
        tipos_informe=TIPOS_INFORME,
        meses_nombres=meses_nombres,
    )


# ------------------- REPORTES DE COORDINACIONES (APARTE) -------------------

def _allowed_reporte(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in {'ppt', 'pptx', 'pdf', 'xlsx', 'xls', 'doc', 'docx', 'csv'}


@app.route('/reportes-coordinaciones')
def reportes_coordinaciones():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_reportes_coord():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))

    mes = request.args.get('mes', '').strip()
    anio = request.args.get('anio', '').strip()
    sede = request.args.get('sede', '').strip()
    coordinacion = request.args.get('coordinacion', '').strip()

    query = ReportesCoordinacion.query
    # Cada coordinador ve solo lo suyo; admin y coordinador_general ven todos. Gerente no accede aquí.
    if not puede_ver_todos_reportes_coord():
        query = query.filter(ReportesCoordinacion.usuario_id == session.get('user_id'))

    if mes:
        try: query = query.filter(ReportesCoordinacion.mes == int(mes))
        except ValueError: pass
    if anio:
        try: query = query.filter(ReportesCoordinacion.anio == int(anio))
        except ValueError: pass
    if sede:
        query = query.filter(ReportesCoordinacion.sede == sede)
    if coordinacion:
        query = query.filter(ReportesCoordinacion.coordinacion.ilike(f'%{coordinacion}%'))

    reportes = query.order_by(ReportesCoordinacion.anio.desc(), ReportesCoordinacion.mes.desc(), ReportesCoordinacion.sede.asc(), ReportesCoordinacion.creado_en.desc()).all()

    meses_nombres = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']
    all_years = db.session.query(ReportesCoordinacion.anio).distinct().all()
    years_available = sorted({int(y[0]) for y in all_years if y[0] is not None}, reverse=True)
    current_year = date.today().year
    if current_year not in years_available:
        years_available = [current_year] + years_available

    # conteo por sede
    base = ReportesCoordinacion.query
    if not puede_ver_todos_reportes_coord():
        base = base.filter(ReportesCoordinacion.usuario_id == session.get('user_id'))
    if mes:
        try: base = base.filter(ReportesCoordinacion.mes == int(mes))
        except ValueError: pass
    if anio:
        try: base = base.filter(ReportesCoordinacion.anio == int(anio))
        except ValueError: pass
    conteo = []
    for s in SEDES:
        if s == 'Consolidado (Todos)':
            continue
        c = base.filter(ReportesCoordinacion.sede == s).count()
        conteo.append({'sede': s, 'cantidad': c})

    return render_template('reportes_coordinaciones.html',
        reportes=reportes,
        sedes=[s for s in SEDES if s != 'Consolidado (Todos)'],
        meses_nombres=meses_nombres,
        years_available=years_available,
        filtros={'mes': mes, 'anio': anio, 'sede': sede, 'coordinacion': coordinacion},
        conteo=conteo,
        total_reportes=len(reportes),
        puede_subir=puede_subir_informes(),
    )


@app.route('/reportes-coordinaciones/subir', methods=['POST'])
def subir_reporte_coordinacion():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_subir_reportes_coord():
        flash('No tiene permiso para subir reportes.', 'danger')
        return redirect(url_for('dashboard'))

    try:
        archivo = request.files.get('archivo')
        if not archivo or not archivo.filename:
            flash('Debe seleccionar un archivo.', 'danger')
            return redirect(url_for('reportes_coordinaciones'))
        if not _allowed_reporte(archivo.filename):
            flash('Formato no permitido. Use PPT, PPTX, PDF, Excel, Word o CSV.', 'danger')
            return redirect(url_for('reportes_coordinaciones'))

        mes = int(request.form['mes'])
        anio = int(request.form['anio'])
        sede = request.form['sede'].strip()
        coordinacion = request.form.get('coordinacion', '').strip()
        responsable = request.form.get('responsable', '').strip()
        observaciones = request.form.get('observaciones', '').strip()
        if not coordinacion:
            flash('Debe indicar la coordinación.', 'danger')
            return redirect(url_for('reportes_coordinaciones'))

        ext = archivo.filename.rsplit('.', 1)[1].lower()
        safe_base = secure_filename(os.path.splitext(archivo.filename)[0])[:50] or 'reporte'
        safe_coord = secure_filename(coordinacion)[:40] or 'coordinacion'
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"{anio}_{mes:02d}_{safe_coord}_{safe_base}_{stamp}.{ext}"
        save_path = os.path.join(REPORTES_COORD_FOLDER, filename)
        archivo.save(save_path)

        reg = ReportesCoordinacion(
            usuario_id=session['user_id'],
            mes=mes, anio=anio, sede=sede,
            coordinacion=coordinacion,
            responsable=responsable,
            nombre_archivo=filename,
            nombre_original=archivo.filename,
            observaciones=observaciones,
        )
        db.session.add(reg)
        db.session.commit()
        flash('Reporte de coordinación subido correctamente.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al subir reporte: {str(e)}', 'danger')
    return redirect(url_for('reportes_coordinaciones', mes=request.form.get('mes',''), anio=request.form.get('anio',''), sede=request.form.get('sede','')))


@app.route('/reportes-coordinaciones/archivo/<path:filename>')
def descargar_reporte_coordinacion(filename):
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_reportes_coord():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))
    filename = os.path.basename(filename)
    rep = ReportesCoordinacion.query.filter_by(nombre_archivo=filename).first()
    if rep and not puede_ver_todos_reportes_coord() and rep.usuario_id != session.get('user_id'):
        flash('No tiene permiso para ver este archivo.', 'danger')
        return redirect(url_for('reportes_coordinaciones'))
    return send_from_directory(REPORTES_COORD_FOLDER, filename, as_attachment=False)


@app.route('/reportes-coordinaciones/<int:id>/eliminar', methods=['POST'])
def eliminar_reporte_coordinacion(id):
    if not login_required():
        return redirect(url_for('login'))
    rep = ReportesCoordinacion.query.get_or_404(id)
    if rol_actual() not in ['administrador', 'admin'] and rep.usuario_id != session.get('user_id'):
        flash('No tiene permiso para eliminar este reporte.', 'danger')
        return redirect(url_for('reportes_coordinaciones'))
    try:
        path = os.path.join(REPORTES_COORD_FOLDER, rep.nombre_archivo)
        if os.path.exists(path):
            os.remove(path)
        db.session.delete(rep)
        db.session.commit()
        flash('Reporte eliminado.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar: {str(e)}', 'danger')
    return redirect(url_for('reportes_coordinaciones'))


@app.route('/informe-de-informes')
def informe_de_informes():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_consolidados():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))

    mes = request.args.get('mes', '').strip()
    anio = request.args.get('anio', '').strip()
    sede = request.args.get('sede', '').strip()
    tipo = request.args.get('tipo', '').strip()

    query = InformesMensuales.query
    if mes:
        try: query = query.filter(InformesMensuales.mes == int(mes))
        except ValueError: pass
    if anio:
        try: query = query.filter(InformesMensuales.anio == int(anio))
        except ValueError: pass
    if sede:
        query = query.filter(InformesMensuales.sede == sede)
    if tipo:
        query = query.filter(InformesMensuales.tipo == tipo)

    informes = query.order_by(InformesMensuales.anio.desc(), InformesMensuales.mes.desc(), InformesMensuales.sede.asc()).all()

    filas = []
    tot_acts = 0
    tot_benef = 0
    for inf in informes:
        path = os.path.join(INFORMES_FOLDER, inf.nombre_archivo)
        extra = extraer_resumen_pptx(path) if os.path.exists(path) and inf.nombre_archivo.lower().endswith('.pptx') else {
            'actividades_reportadas': None, 'beneficiarios': None, 'programas': [], 'texto_resumen': 'Archivo no PPTX o no encontrado en carpeta.'
        }
        if extra.get('actividades_reportadas'):
            tot_acts += int(extra['actividades_reportadas'])
        if extra.get('beneficiarios'):
            tot_benef += int(extra['beneficiarios'])
        filas.append({'inf': inf, 'extra': extra})

    meses_nombres = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']
    all_years = db.session.query(InformesMensuales.anio).distinct().all()
    years_available = sorted({int(y[0]) for y in all_years if y[0] is not None}, reverse=True)
    current_year = date.today().year
    if current_year not in years_available:
        years_available = [current_year] + years_available

    return render_template('informe_de_informes.html',
        filas=filas,
        filtros={'mes':mes,'anio':anio,'sede':sede,'tipo':tipo},
        sedes=SEDES, tipos_informe=TIPOS_INFORME,
        meses_nombres=meses_nombres, years_available=years_available,
        tot_acts=tot_acts, tot_benef=tot_benef, total=len(filas)
    )


@app.route('/resumen-informes')
def resumen_informes():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_consolidados():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))

    hoy = date.today()
    anio = int(request.args.get('anio', hoy.year))
    periodo = request.args.get('periodo', 'mes')  # mes|trimestre|semestre|anual
    valor = request.args.get('valor', str(hoy.month))
    try:
        valor_int = int(valor)
    except ValueError:
        valor_int = hoy.month

    # normalizar valor
    if periodo == 'trimestre':
        valor_int = min(max(valor_int, 1), 4)
    elif periodo == 'semestre':
        valor_int = min(max(valor_int, 1), 2)
    elif periodo == 'anual':
        valor_int = 1
    else:
        periodo = 'mes'
        valor_int = min(max(valor_int, 1), 12)

    desde, hasta, etiqueta = rango_periodo(anio, periodo, valor_int)

    acts = Actividades.query.filter(
        Actividades.fecha_actividad >= desde,
        Actividades.fecha_actividad <= hasta
    ).order_by(Actividades.fecha_actividad.asc()).all()

    def sede_de(a):
        return (a.sede or '').strip() or 'Sin sede asignada'

    sedes_base = [s for s in SEDES if s != 'Consolidado (Todos)']
    sedes_detectadas = sorted({sede_de(a) for a in acts})

    sede_filtro = request.args.get('sede', '').strip()
    acts_filtradas = acts
    if sede_filtro and sede_filtro != 'Consolidado (Todos)':
        acts_filtradas = [a for a in acts if sede_de(a) == sede_filtro]

    def stats(items):
        return {
            'total': len(items),
            'realizadas': len([a for a in items if a.estado == 'Realizada']),
            'programadas': len([a for a in items if a.estado == 'Programada']),
            'suspendidas': len([a for a in items if a.estado == 'Suspendida']),
            'beneficiarios': sum((a.cantidad_beneficiarios or 0) for a in items),
        }

    resumen = []
    for prog, tipos in PROGRAMAS_ACTIVIDADES.items():
        items_prog = [a for a in acts_filtradas if a.programa_gestion == prog]
        fila = {'programa': prog, **stats(items_prog), 'tipos': []}
        tipos_conocidos = set(tipos)
        all_tipos = list(tipos)
        for a in items_prog:
            if a.tipo_actividad not in tipos_conocidos:
                all_tipos.append(a.tipo_actividad)
                tipos_conocidos.add(a.tipo_actividad)
        for tname in all_tipos:
            items_tipo = [a for a in items_prog if a.tipo_actividad == tname]
            st = stats(items_tipo)
            if st['total'] > 0 or (tname in tipos and len(all_tipos) > 1):
                fila['tipos'].append({'tipo': tname, **st})
        resumen.append(fila)

    total_general = stats(acts_filtradas)

    resumen_sedes = []
    for s in sedes_base:
        items = [a for a in acts if sede_de(a) == s]
        resumen_sedes.append({'sede': s, **stats(items)})
    extras = sorted({sede_de(a) for a in acts if sede_de(a) not in sedes_base})
    for s in extras:
        items = [a for a in acts if sede_de(a) == s]
        resumen_sedes.append({'sede': s, **stats(items)})

    consolidado = stats(acts)
    meses_nombres = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']

    return render_template('resumen_informes.html',
        anio=anio, periodo=periodo, valor=valor_int,
        desde=desde, hasta=hasta, etiqueta=etiqueta,
        resumen=resumen, total_general=total_general,
        resumen_sedes=resumen_sedes, consolidado=consolidado,
        meses_nombres=meses_nombres,
        sede_filtro=sede_filtro,
        sedes_detectadas=sedes_detectadas,
        sedes_base=sedes_base,
    )

@app.route('/indicadores')
def indicadores():
    if not login_required():
        return redirect(url_for('login'))
    if not puede_ver_consolidados():
        flash('No tiene permiso para ver esta sección.', 'danger')
        return redirect(url_for('dashboard'))

    hoy = date.today()
    anio = int(request.args.get('anio', hoy.year))
    periodo = request.args.get('periodo', 'trimestre')  # mes | trimestre | semestre | anual
    valor = int(request.args.get('valor', (hoy.month - 1) // 3 + 1))

    desde, hasta, etiqueta = rango_periodo(anio, periodo, valor)
    acts = Actividades.query.filter(
        Actividades.fecha_actividad >= desde,
        Actividades.fecha_actividad <= hasta
    ).all()

    data = calcular_kpis_y_consejos(acts, hoy=hoy)
    return render_template('indicadores.html', data=data, etiqueta=etiqueta, anio=anio, periodo=periodo, valor=valor)
@app.errorhandler(413)
def archivo_muy_grande(e):
    flash('El archivo es demasiado grande. Límite actual: 100 MB.', 'danger')
    return redirect(request.referrer or url_for('dashboard'))

# --- INICIALIZACION ---
with app.app_context():
    db.create_all()
    asegurar_columnas()
    seed_usuarios()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug = os.environ.get('FLASK_DEBUG', '1') == '1'
    app.run(debug=debug, host='0.0.0.0', port=port)

