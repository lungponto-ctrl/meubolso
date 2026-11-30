from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from app import db
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash


def parse_valor_br(raw_value) -> float:
    """Converte valores como '1.250,50', '1250,50' ou '1250.50' para float."""
    if raw_value is None:
        return 0.0
    texto = str(raw_value).strip().replace('R$', '').replace(' ', '')
    if not texto:
        return 0.0

    if ',' in texto:
        texto = texto.replace('.', '').replace(',', '.')
    elif texto.count('.') > 1:
        partes = texto.split('.')
        texto = ''.join(partes[:-1]) + '.' + partes[-1]

    try:
        dec = Decimal(texto).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return float(dec)
    except (InvalidOperation, ValueError):
        return 0.0


def formatar_valor_br(valor) -> str:
    """Formata número para padrão brasileiro com ponto nos milhares e vírgula nos centavos: 1.250,50."""
    try:
        dec = Decimal(str(valor or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        dec = Decimal('0.00')

    sinal = '-' if dec < 0 else ''
    absoluto = abs(dec)
    inteiro, centavos = f'{absoluto:.2f}'.split('.')

    inteiro_formatado = ''
    for idx, digito in enumerate(reversed(inteiro)):
        if idx > 0 and idx % 3 == 0:
            inteiro_formatado = '.' + inteiro_formatado
        inteiro_formatado = digito + inteiro_formatado

    return f'{sinal}{inteiro_formatado},{centavos}'


class Usuario(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)

    # Relacionamentos para isolar os dados de cada usuário
    contas = db.relationship('Conta', backref='usuario', lazy=True, cascade='all, delete-orphan')
    cartoes = db.relationship('Cartao', backref='usuario', lazy=True, cascade='all, delete-orphan')
    transacoes = db.relationship('Transacao', backref='usuario', lazy=True, cascade='all, delete-orphan')
    configuracao = db.relationship('Configuracao', backref='usuario', uselist=False, cascade='all, delete-orphan')
    recorrentes = db.relationship('ContaRecorrente', backref='usuario', lazy=True, cascade='all, delete-orphan')
    ajustes_recorrentes = db.relationship('AjusteRecorrenteMes', backref='usuario', lazy=True, cascade='all, delete-orphan')
    ajustes_salarios = db.relationship('AjusteSalarioMes', backref='usuario', lazy=True, cascade='all, delete-orphan')

    def set_password(self, password):
        # Validação rigorosa de senha forte
        if len(password) < 6:
            raise ValueError("A senha deve ter pelo menos 6 caracteres.")
        if not any(char.isdigit() for char in password) or not any(char.isalpha() for char in password):
            raise ValueError("A senha deve conter uma combinação de letras e números para ser segura.")

        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Conta(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    tipo = db.Column(db.String(50), nullable=False)
    saldo_inicial = db.Column(db.Float, default=0.0)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)

    @property
    def saldo_atual(self):
        total_receitas = sum(t.valor for t in self.transacoes if t.tipo == 'receita')
        total_despesas = sum(t.valor for t in self.transacoes if t.tipo == 'despesa')
        return self.saldo_inicial + total_receitas - total_despesas


class Cartao(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    limite = db.Column(db.Float, nullable=False, default=0.0)
    dia_fechamento = db.Column(db.Integer, nullable=False, default=1)
    dia_vencimento = db.Column(db.Integer, nullable=False, default=10)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)

    @property
    def fatura_atual(self):
        return sum(t.valor for t in self.transacoes if t.tipo == 'despesa')

    @property
    def limite_disponivel(self):
        return self.limite - self.fatura_atual


class Transacao(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    descricao = db.Column(db.String(150), nullable=False)
    valor = db.Column(db.Float, nullable=False)
    tipo = db.Column(db.String(20), nullable=False)  # 'receita' ou 'despesa'
    categoria = db.Column(db.String(100), nullable=False, default='Diversos')
    data = db.Column(db.DateTime, default=datetime.utcnow)

    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)

    conta_id = db.Column(db.Integer, db.ForeignKey('conta.id'), nullable=True)
    conta = db.relationship('Conta', backref=db.backref('transacoes', lazy=True, cascade='all, delete-orphan'))

    cartao_id = db.Column(db.Integer, db.ForeignKey('cartao.id'), nullable=True)
    cartao = db.relationship('Cartao', backref=db.backref('transacoes', lazy=True, cascade='all, delete-orphan'))

    parcela_atual = db.Column(db.Integer, default=1)
    total_parcelas = db.Column(db.Integer, default=1)


class Configuracao(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    meta_gastos = db.Column(db.Float, default=3000.00, nullable=False)
    salario_base = db.Column(db.Float, default=0.00, nullable=False)
    dia_salario = db.Column(db.Integer, default=5, nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), unique=True, nullable=False)

    def salario_no_mes(self, ano_mes: str) -> float:
        ajuste = AjusteSalarioMes.query.filter_by(
            usuario_id=self.usuario_id,
            ano_mes=ano_mes
        ).first()
        return float(ajuste.valor_salario) if ajuste else float(self.salario_base or 0.0)


class AjusteSalarioMes(db.Model):
    """Permite alterar o salário apenas em um mês específico ('YYYY-MM') sem mudar o salário fixo."""
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    ano_mes = db.Column(db.String(7), nullable=False)  # Ex: '2026-12'
    valor_salario = db.Column(db.Float, nullable=False)

    __table_args__ = (
        db.UniqueConstraint('usuario_id', 'ano_mes', name='uq_usuario_salario_mes'),
    )


class ContaRecorrente(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    descricao = db.Column(db.String(150), nullable=False)
    valor = db.Column(db.Float, nullable=False)  # Valor fixo padrão para os meses
    dia_vencimento = db.Column(db.Integer, nullable=False)
    categoria = db.Column(db.String(100), nullable=False, default='Contas Fixas')
    tipo_despesa = db.Column(db.String(50), nullable=False, default='Fixa')

    # Controle de Parcelamentos
    parcela_atual = db.Column(db.Integer, default=1)
    total_parcelas = db.Column(db.Integer, default=1)
    mes_inicio = db.Column(db.String(7), nullable=True)
    ultimo_mes_pago = db.Column(db.String(7), nullable=True)

    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)

    conta_id = db.Column(db.Integer, db.ForeignKey('conta.id'), nullable=True)
    conta = db.relationship('Conta', backref=db.backref('recorrentes', lazy=True))

    ajustes_mensais = db.relationship(
        'AjusteRecorrenteMes',
        backref='conta_recorrente',
        lazy=True,
        cascade='all, delete-orphan'
    )

    def esta_pago_no_mes(self, mes_referencia):
        return self.ultimo_mes_pago == mes_referencia

    def valor_no_mes(self, ano_mes: str) -> float:
        """Retorna o valor específico do mês se houver ajuste, ou o valor fixo padrão."""
        ajuste = AjusteRecorrenteMes.query.filter_by(
            conta_recorrente_id=self.id,
            ano_mes=ano_mes
        ).first()
        if ajuste is not None:
            return float(ajuste.valor_mes)
        return float(self.valor or 0.0)

    @property
    def parcelas_restantes(self):
        if self.total_parcelas <= 1:
            return 0
        restam = self.total_parcelas - self.parcela_atual
        return max(0, restam)

    @property
    def mes_termino(self):
        if self.total_parcelas <= 1 or not self.mes_inicio:
            return None
        try:
            ano, mes = map(int, self.mes_inicio.split('-'))
            mes_total = mes + (self.total_parcelas - 1)
            ano += (mes_total - 1) // 12
            mes = ((mes_total - 1) % 12) + 1
            return f"{ano:04d}-{mes:02d}"
        except Exception:
            return None


class AjusteRecorrenteMes(db.Model):
    """Permite alterar o valor de uma despesa/receita recorrente apenas em um mês específico ('YYYY-MM')."""
    id = db.Column(db.Integer, primary_key=True)
    conta_recorrente_id = db.Column(db.Integer, db.ForeignKey('conta_recorrente.id'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    ano_mes = db.Column(db.String(7), nullable=False)  # Ex: '2026-12'
    valor_mes = db.Column(db.Float, nullable=False)

    __table_args__ = (
        db.UniqueConstraint('conta_recorrente_id', 'ano_mes', name='uq_recorrente_ano_mes'),
    )