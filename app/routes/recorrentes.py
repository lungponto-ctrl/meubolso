from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app import db
from app.models import (
    ContaRecorrente,
    Conta,
    Transacao,
    AjusteRecorrenteMes,
    parse_valor_br,
    formatar_valor_br,
)

recorrentes_bp = Blueprint('recorrentes', __name__, url_prefix='/recorrentes')


def _resolver_categoria(form_data, padrao='Outros'):
    categoria = (form_data.get('categoria') or padrao).strip() or padrao
    outra_categoria = (form_data.get('outra_categoria') or '').strip()
    if categoria == 'Outros' and outra_categoria:
        return outra_categoria
    return categoria


def _diff_meses(mes_inicial: str, mes_alvo: str) -> int:
    """Retorna a diferença em meses entre mes_alvo e mes_inicial ('YYYY-MM')."""
    try:
        ano_i, mes_i = map(int, mes_inicial.split('-'))
        ano_a, mes_a = map(int, mes_alvo.split('-'))
        return (ano_a - ano_i) * 12 + (mes_a - mes_i)
    except Exception:
        return 0


def _parcela_no_mes(item: ContaRecorrente, mes_filtro: str, mes_atual_sistema: str):
    """
    Calcula qual parcela corresponde ao mês selecionado.
    Retorna:
      - numero_parcela (int) se o item estiver ativo no mês
      - None se o parcelamento já tiver encerrado antes de mes_filtro
    """
    total = int(item.total_parcelas or 1)
    if total <= 1:
        return 1

    if item.mes_inicio:
        offset = _diff_meses(item.mes_inicio, mes_filtro)
        if offset < 0:
            return None
        parcela = offset + 1
        if parcela > total:
            return None
        return parcela

    base = int(item.parcela_atual or 1)
    offset = _diff_meses(mes_atual_sistema, mes_filtro)
    parcela = base + offset
    if parcela < 1:
        return 1
    if parcela > total:
        return None
    return parcela


@recorrentes_bp.route('/', methods=['GET', 'POST'])
@login_required
def index():
    mes_atual = datetime.utcnow().strftime('%Y-%m')
    mes_filtro = request.args.get('mes', mes_atual)
    ordenar_por = request.args.get('ordenar', 'vencimento')

    if request.method == 'POST':
        descricao = request.form.get('descricao', '').strip()
        valor = parse_valor_br(request.form.get('valor'))

        try:
            dia_vencimento = int(request.form.get('dia_vencimento') or 10)
        except ValueError:
            dia_vencimento = 10

        try:
            total_parcelas = int(request.form.get('total_parcelas') or 1)
        except ValueError:
            total_parcelas = 1

        categoria = _resolver_categoria(request.form, padrao='Outros')
        tipo_despesa = request.form.get('tipo_despesa', 'Fixa').strip() or 'Fixa'

        mes_inicio_form = request.form.get('mes_inicio', '').strip()
        mes_inicio = mes_inicio_form if mes_inicio_form else mes_filtro

        conta_id_raw = request.form.get('conta_id')
        conta_id = None
        if conta_id_raw:
            try:
                conta_valida = Conta.query.filter_by(id=int(conta_id_raw), usuario_id=current_user.id).first()
                conta_id = conta_valida.id if conta_valida else None
            except ValueError:
                conta_id = None

        if descricao and valor > 0:
            nova_conta = ContaRecorrente(
                descricao=descricao,
                valor=valor,
                dia_vencimento=dia_vencimento,
                categoria=categoria,
                tipo_despesa=tipo_despesa,
                total_parcelas=total_parcelas,
                parcela_atual=1,
                mes_inicio=mes_inicio,
                conta_id=conta_id,
                usuario_id=current_user.id
            )
            db.session.add(nova_conta)
            db.session.commit()
            flash('Compromisso cadastrado com sucesso!', 'success')
        else:
            flash('Preencha a descrição corretamente e informe um valor maior que zero.', 'danger')

        return redirect(url_for('recorrentes.index', mes=mes_filtro, ordenar=ordenar_por))

    contas_recorrentes = ContaRecorrente.query.filter_by(usuario_id=current_user.id).all()
    contas_bancarias = Conta.query.filter_by(usuario_id=current_user.id).all()

    ajustes_mes = AjusteRecorrenteMes.query.filter_by(
        usuario_id=current_user.id,
        ano_mes=mes_filtro
    ).all()
    ids_com_ajuste = {aj.conta_recorrente_id for aj in ajustes_mes}

    itens_ativos = []
    for item in contas_recorrentes:
        if item.mes_inicio and mes_filtro < item.mes_inicio:
            continue
        parcela_mes = _parcela_no_mes(item, mes_filtro, mes_atual)
        if parcela_mes is None:
            continue
        itens_ativos.append((item, parcela_mes))

    if ordenar_por == 'vencimento_desc':
        itens_ativos.sort(key=lambda pair: (-(pair[0].dia_vencimento or 0), (pair[0].descricao or '').lower()))
    elif ordenar_por == 'cadastro':
        itens_ativos.sort(key=lambda pair: pair[0].id or 0)
    else:
        ordenar_por = 'vencimento'
        itens_ativos.sort(key=lambda pair: ((pair[0].dia_vencimento or 0), (pair[0].descricao or '').lower()))

    itens_view = []
    totais_grupo = {}
    total_despesas_mes = 0.0

    for item, parcela_mes in itens_ativos:
        valor_mes = item.valor_no_mes(mes_filtro)
        tem_ajuste_mes = item.id in ids_com_ajuste

        total_despesas_mes += valor_mes
        grupo = item.categoria or 'Outros'
        totais_grupo[grupo] = totais_grupo.get(grupo, 0.0) + valor_mes

        itens_view.append({
            'obj': item,
            'parcela_exibida': parcela_mes,
            'valor_mes': valor_mes,
            'valor_mes_fmt': formatar_valor_br(valor_mes),
            'valor_fixo_fmt': formatar_valor_br(item.valor),
            'tem_ajuste_mes': tem_ajuste_mes,
        })

    grafico_grupos = []
    for grupo, total_g in sorted(totais_grupo.items(), key=lambda x: x[1], reverse=True):
        percentual = round((total_g / total_despesas_mes) * 100, 1) if total_despesas_mes > 0 else 0.0
        grafico_grupos.append({
            'grupo': grupo,
            'valor': round(total_g, 2),
            'valor_fmt': formatar_valor_br(total_g),
            'percentual': percentual,
        })

    return render_template(
        'recorrentes.html',
        contas_recorrentes=contas_recorrentes,
        itens_view=itens_view,
        contas_bancarias=contas_bancarias,
        mes_atual=mes_filtro,
        ordenar_por=ordenar_por,
        total_despesas_fmt=formatar_valor_br(total_despesas_mes),
        grafico_grupos=grafico_grupos,
        formatar_valor_br=formatar_valor_br,
    )


@recorrentes_bp.route('/pagar/<int:id>', methods=['POST'])
@login_required
def pagar(id):
    conta_rec = ContaRecorrente.query.filter_by(id=id, usuario_id=current_user.id).first_or_404()
    mes_atual = datetime.utcnow().strftime('%Y-%m')
    mes_filtro = request.form.get('mes_referencia') or mes_atual
    ordenar_por = request.form.get('ordenar') or 'vencimento'

    valor_a_pagar = conta_rec.valor_no_mes(mes_filtro)
    conta_rec.ultimo_mes_pago = mes_filtro

    parcela_pgto = _parcela_no_mes(conta_rec, mes_filtro, mes_atual) or (conta_rec.parcela_atual or 1)

    desc_transacao = f"[Fixa] {conta_rec.descricao}"
    if conta_rec.total_parcelas > 1:
        desc_transacao = f"[Parcela {parcela_pgto}/{conta_rec.total_parcelas}] {conta_rec.descricao}"

    try:
        ano, mes = map(int, mes_filtro.split('-'))
        dia_seguro = min(max(int(conta_rec.dia_vencimento or 1), 1), 28)
        data_ref = datetime(ano, mes, dia_seguro, 12, 0, 0)
    except Exception:
        data_ref = datetime.utcnow()

    nova_transacao = Transacao(
        descricao=desc_transacao,
        valor=valor_a_pagar,
        tipo='despesa',
        categoria=conta_rec.categoria,
        conta_id=conta_rec.conta_id,
        data=data_ref,
        usuario_id=current_user.id
    )

    if conta_rec.total_parcelas > 1:
        conta_rec.parcela_atual = min(parcela_pgto + 1, conta_rec.total_parcelas)

    db.session.add(nova_transacao)
    db.session.commit()

    flash(f'Compromisso "{conta_rec.descricao}" ({formatar_valor_br(valor_a_pagar)}) marcado como pago!', 'success')
    return redirect(url_for('recorrentes.index', mes=mes_filtro, ordenar=ordenar_por))


@recorrentes_bp.route('/estornar/<int:id>', methods=['POST'])
@login_required
def estornar(id):
    conta_rec = ContaRecorrente.query.filter_by(id=id, usuario_id=current_user.id).first_or_404()
    mes_filtro = request.form.get('mes_referencia') or datetime.utcnow().strftime('%Y-%m')
    ordenar_por = request.form.get('ordenar') or 'vencimento'

    try:
        if conta_rec.total_parcelas > 1 and conta_rec.parcela_atual > 1:
            conta_rec.parcela_atual -= 1

        query_tx = Transacao.query.filter_by(
            usuario_id=current_user.id,
            tipo='despesa',
            categoria=conta_rec.categoria
        ).filter(
            Transacao.descricao.contains(conta_rec.descricao)
        )

        if mes_filtro:
            try:
                ano, mes = mes_filtro.split('-')
                query_tx = query_tx.filter(
                    db.extract('year', Transacao.data) == int(ano),
                    db.extract('month', Transacao.data) == int(mes)
                )
            except ValueError:
                pass

        tx_pagamento = query_tx.order_by(Transacao.id.desc()).first()
        if tx_pagamento:
            db.session.delete(tx_pagamento)

        if conta_rec.ultimo_mes_pago == mes_filtro:
            conta_rec.ultimo_mes_pago = None

        db.session.commit()
        flash(f'Pagamento de "{conta_rec.descricao}" estornado para {mes_filtro}!', 'info')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao estornar pagamento: {e}', 'danger')

    return redirect(url_for('recorrentes.index', mes=mes_filtro, ordenar=ordenar_por))


@recorrentes_bp.route('/editar/<int:id>', methods=['POST'])
@login_required
def editar(id):
    conta_rec = ContaRecorrente.query.filter_by(id=id, usuario_id=current_user.id).first_or_404()
    mes_filtro = request.form.get('mes_referencia') or request.args.get('mes') or datetime.utcnow().strftime('%Y-%m')
    ordenar_por = request.form.get('ordenar') or 'vencimento'
    escopo = request.form.get('escopo_valor', 'fixo')

    try:
        nova_descricao = request.form.get('descricao', '').strip()
        if nova_descricao:
            conta_rec.descricao = nova_descricao

        valor_informado = parse_valor_br(request.form.get('valor'))

        try:
            conta_rec.dia_vencimento = int(request.form.get('dia_vencimento') or 10)
        except ValueError:
            conta_rec.dia_vencimento = 10

        conta_rec.tipo_despesa = request.form.get('tipo_despesa', 'Fixa').strip() or 'Fixa'

        try:
            conta_rec.total_parcelas = int(request.form.get('total_parcelas') or 1)
        except ValueError:
            conta_rec.total_parcelas = 1

        conta_rec.categoria = _resolver_categoria(request.form, padrao='Outros')

        conta_id_raw = request.form.get('conta_id')
        if conta_id_raw:
            try:
                conta_valida = Conta.query.filter_by(id=int(conta_id_raw), usuario_id=current_user.id).first()
                conta_rec.conta_id = conta_valida.id if conta_valida else None
            except ValueError:
                conta_rec.conta_id = None
        else:
            conta_rec.conta_id = None

        if escopo == 'mes':
            ajuste = AjusteRecorrenteMes.query.filter_by(
                conta_recorrente_id=conta_rec.id,
                usuario_id=current_user.id,
                ano_mes=mes_filtro
            ).first()
            if ajuste:
                ajuste.valor_mes = valor_informado
            else:
                ajuste = AjusteRecorrenteMes(
                    conta_recorrente_id=conta_rec.id,
                    usuario_id=current_user.id,
                    ano_mes=mes_filtro,
                    valor_mes=valor_informado
                )
                db.session.add(ajuste)
            flash(f'Valor alterado apenas para {mes_filtro}!', 'success')
        else:
            conta_rec.valor = valor_informado
            flash('Valor fixo atualizado para os meses!', 'success')

        db.session.commit()
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao atualizar compromisso: {e}', 'danger')

    return redirect(url_for('recorrentes.index', mes=mes_filtro, ordenar=ordenar_por))


@recorrentes_bp.route('/repor-fixo/<int:id>', methods=['POST'])
@login_required
def repor_fixo(id):
    conta_rec = ContaRecorrente.query.filter_by(id=id, usuario_id=current_user.id).first_or_404()
    mes_filtro = request.form.get('mes_referencia') or request.args.get('mes') or datetime.utcnow().strftime('%Y-%m')
    ordenar_por = request.form.get('ordenar') or 'vencimento'

    ajuste = AjusteRecorrenteMes.query.filter_by(
        conta_recorrente_id=conta_rec.id,
        usuario_id=current_user.id,
        ano_mes=mes_filtro
    ).first()

    if ajuste:
        db.session.delete(ajuste)
        db.session.commit()
        flash(f'Valor de {mes_filtro} voltou ao padrão fixo.', 'info')

    return redirect(url_for('recorrentes.index', mes=mes_filtro, ordenar=ordenar_por))


@recorrentes_bp.route('/excluir/<int:id>', methods=['POST'])
@login_required
def excluir(id):
    conta_rec = ContaRecorrente.query.filter_by(id=id, usuario_id=current_user.id).first_or_404()
    mes_filtro = request.form.get('mes_referencia') or request.args.get('mes') or datetime.utcnow().strftime('%Y-%m')
    ordenar_por = request.form.get('ordenar') or 'vencimento'
    db.session.delete(conta_rec)
    db.session.commit()
    flash('Item removido com sucesso.', 'info')
    return redirect(url_for('recorrentes.index', mes=mes_filtro, ordenar=ordenar_por))