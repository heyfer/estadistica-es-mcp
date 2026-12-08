"""T3.1: seam `evals.run.main(argv) -> int`, contra fixtures grabadas (offline)."""
import json
from pathlib import Path

import pytest
import hostile
import yaml
from conftest import DATOS_URL

import evals.run as run
from estadistica_es_mcp import ine

REAL_GOLDEN = Path(run.GOLDEN)
ORACULO = "https://www.ine.es/consul/serie.do?s=IPC251852&nult=12&L=0"
TABLA = {"Grupos ECOICOP": "Índice general", "Tipo de dato": "Índice"}
TABLAS_URL = "https://servicios.ine.es/wstempus/js/ES/TABLAS_OPERACION/IPC"
PEQ = [24077, 24078, 24079, 24080, 24081, 35083, 76134, 53458, 53459]  # tablas con fixture
BUSCA = {"operacion": "IPC", "texto": "general"}


def case(id="G-01", tipo="valor", llamada=None, esperado=None, **kw):
    base = {
        "id": id, "tipo": tipo, "pregunta": "q", "oraculo": ORACULO, "confirmado": True,
        "llamada": llamada or {"tool": "ine_serie", "args": {"cod": "IPC251852", "ultimos": 2}},
        "esperado": esperado or {"serie": "IPC251852", "periodo": "2025-12", "valor": 119.942},
    }
    return {**base, **kw}


@pytest.fixture
def go(tmp_path, monkeypatch, capsys):
    """Escribe un golden mínimo, ejecuta main y devuelve (código, resumen, fichero de run, casos)."""
    monkeypatch.setattr(run, "RUNS", tmp_path / "runs")

    def _go(cases, *argv, raw=None):
        g = tmp_path / "golden.yaml"
        raw = yaml.safe_dump(cases, allow_unicode=True) if raw is None else raw
        g.write_bytes(raw.encode("utf-8") if isinstance(raw, str) else raw)
        monkeypatch.setattr(run, "GOLDEN", g)
        rc = run.main(list(argv))
        out = capsys.readouterr().out.strip().splitlines()
        assert len(out) == 1  # una sola línea JSON
        files = sorted((tmp_path / "runs").glob("*.json")) if (tmp_path / "runs").exists() else []
        return rc, json.loads(out[0]), files

    return _go


def only(cases, *argv, go):
    rc, out, files = go(cases, *argv)
    return rc, out, (json.loads(files[0].read_text("utf-8")) if files else None)


# ---------- valor

def test_valor_pasa(go):
    rc, out, f = only([case()], go=go)
    assert rc == 0 and out["pasados"] == 1 and out["fallidos"] == 0 and out["confirmados"] == 1
    assert f["casos"][0]["resultado"] == "pass"


def test_valor_data_type_exacto(go):
    rc, out, _ = only([case(esperado={"serie": "IPC251852", "periodo": "2025-12", "valor": 119.942, "data_type": "1"})], go=go)
    assert rc == 0
    rc, out, _ = only([case(esperado={"serie": "IPC251852", "periodo": "2025-12", "valor": 119.942, "data_type": "2"})], go=go)
    assert rc == 1


def test_valor_distinto_falla_con_exit_1(go):
    rc, out, f = only([case(esperado={"serie": "IPC251852", "periodo": "2025-12", "valor": 119.943})], go=go)
    assert rc == 1 and out["fallidos"] == 1 and out["pasados"] == 0
    assert f["casos"][0]["resultado"] == "fail" and f["casos"][0]["detalle"]


def test_valor_periodo_ausente_falla(go):
    rc, out, _ = only([case(esperado={"serie": "IPC251852", "periodo": "2024-01", "valor": 1.0})], go=go)
    assert rc == 1


def test_valor_tabla_filtrada_pasa(go):
    c = case(llamada={"tool": "ine_tabla", "args": {"tabla": "50902", "filtros": TABLA, "ultimos": 2}})
    assert only([c], go=go)[0] == 0


def mutate_result(monkeypatch, fn):
    """Envuelve run.call y altera la respuesta (D-10: copia en memoria de una respuesta real)."""
    orig = run.call

    async def hostile(client, tool, args):
        return fn(await orig(client, tool, args))

    monkeypatch.setattr(run, "call", hostile)


def test_valor_recibo_url_distinta_falla(go, monkeypatch):
    def f(r):
        r.structured_content["observations"][1]["receipt"]["url"] += "&x=1"
        return r
    mutate_result(monkeypatch, f)
    rc, _, rf = only([case()], go=go)
    assert rc == 1 and "url" in rf["casos"][0]["detalle"]


def test_valor_hash_distinto_falla(go, monkeypatch):
    monkeypatch.setattr(run, "canonical_sha256", lambda obs: "0" * 64)
    rc, _, f = only([case()], go=go)
    assert rc == 1 and "sha256" in f["casos"][0]["detalle"]


def test_valor_recibo_fuente_distinta_falla(go, monkeypatch):
    def f(r):
        r.structured_content["observations"][0]["receipt"]["source"] = "OTRA"
        return r
    mutate_result(monkeypatch, f)
    rc, _, rf = only([case()], go=go)
    assert rc == 1 and "source" in rf["casos"][0]["detalle"]


def test_valor_freshness_status_none_falla(go, monkeypatch):
    def f(r):
        r.structured_content["freshness"]["status"] = None
        return r
    mutate_result(monkeypatch, f)
    assert only([case()], go=go)[0] == 1


# ---------- derivado

def test_derivado_pasa_con_dos_recibos(go):
    c = case(tipo="derivado",
             llamada={"tool": "variacion", "args": {"serie": "IPC251852", "desde": "2025-11", "hasta": "2025-12", "ultimos": 2}},
             esperado={"absoluta": 0.41, "porcentual": 0.343})
    assert only([c], go=go)[0] == 0
    c["esperado"]["porcentual"] = 0.344
    assert only([c], go=go)[0] == 1


def test_derivado_recibo_perdido_falla(go, monkeypatch):
    def f(r):
        if r.structured_content and "receipts" in r.structured_content:
            r.structured_content["receipts"].pop()
        return r
    mutate_result(monkeypatch, f)
    c = case(tipo="derivado",
             llamada={"tool": "variacion", "args": {"serie": "IPC251852", "desde": "2025-11", "hasta": "2025-12", "ultimos": 2}},
             esperado={"absoluta": 0.41, "porcentual": 0.343})
    rc, _, rf = only([c], go=go)
    assert rc == 1 and "recibos" in rf["casos"][0]["detalle"]


# ---------- obsolescencia

def test_obsolescencia_status_discontinuada(go):
    ok = case(tipo="obsolescencia", esperado={"status": "discontinuada"})
    bad = case(tipo="obsolescencia", esperado={"status": "vigente"})
    assert only([ok], go=go)[0] == 0
    assert only([bad], go=go)[0] == 1


def buscar(net, **esp):
    net.mutate(TABLAS_URL, lambda b: [t for t in b if t["Id"] in PEQ])
    return case(tipo="obsolescencia", llamada={"tool": "ine_buscar_series", "args": BUSCA}, esperado=esp)


def test_buscar_contiene_y_no_contiene(go, net):
    c = buscar(net, contiene=["IPC290751"], no_contiene=["IPC251852"])
    assert only([c], go=go)[0] == 0


def test_buscar_no_contiene_violado_falla(go, net):
    c = buscar(net, no_contiene=["IPC290751"])
    rc, _, f = only([c], go=go)
    assert rc == 1 and "IPC290751" in f["casos"][0]["detalle"]


def test_buscar_contiene_ausente_falla(go, net):
    assert only([buscar(net, contiene=["IPC251852"])], go=go)[0] == 1


# ---------- rechazo

def rechazo(llamada, error="NOT_FOUND"):
    return case(tipo="rechazo", llamada=llamada, esperado={"error": error})


def test_rechazo_not_found_sin_structured_content(go):
    c = rechazo({"tool": "ine_serie", "args": {"cod": "XXX000000"}})
    rc, out, _ = only([c], go=go)
    assert rc == 0
    assert only([rechazo({"tool": "ine_serie", "args": {"cod": "XXX000000"}}, "INVALID_ARGUMENT")], go=go)[0] == 1


def test_rechazo_invalid_argument(go):
    c = rechazo({"tool": "ine_serie", "args": {"cod": "IPC290751", "ultimos": 121}}, "INVALID_ARGUMENT")
    assert only([c], go=go)[0] == 0


def test_rechazo_sin_error_falla(go):
    assert only([rechazo({"tool": "ine_serie", "args": {"cod": "IPC251852", "ultimos": 2}})], go=go)[0] == 1


def test_rechazo_con_structured_content_falla(go, monkeypatch):
    def f(r):
        r.structured_content = {"observations": []}
        return r
    mutate_result(monkeypatch, f)
    rc, _, rf = only([rechazo({"tool": "ine_serie", "args": {"cod": "XXX000000"}})], go=go)
    assert rc == 1 and "structured_content" in rf["casos"][0]["detalle"]


def test_rechazo_sin_prefijo_del_sdk_falla(go, monkeypatch):
    def f(r):
        r.content[0].text = r.content[0].text.replace("Error executing tool ine_serie: ", "")
        return r
    mutate_result(monkeypatch, f)
    rc, _, rf = only([rechazo({"tool": "ine_serie", "args": {"cod": "XXX000000"}})], go=go)
    assert rc == 1 and "sin cuerpo tipado" in rf["casos"][0]["detalle"]


def test_caso_que_lanza_cuenta_fail_y_el_siguiente_corre(go, monkeypatch):
    orig = run.call

    async def boom(client, tool, args):
        if args.get("cod") == "BOOM":
            raise RuntimeError("x")
        return await orig(client, tool, args)

    monkeypatch.setattr(run, "call", boom)
    bad = case(llamada={"tool": "ine_serie", "args": {"cod": "BOOM", "ultimos": 2}})
    rc, out, rf = only([bad, case("G-02")], go=go)
    assert rc == 1 and [c["resultado"] for c in rf["casos"]] == ["fail", "pass"]


# ---------- confirmación, exit codes, fichero de run

def test_sin_confirmar_no_cuenta_y_todo_sin_confirmar_es_exit_2(go):
    rc, out, _ = only([case(confirmado=False)], go=go)
    assert rc == 2
    assert out == {"confirmados": 0, "pasados": 0, "fallidos": 0, "total": 1,
                   "sin_confirmar": {"pasados": 1, "fallidos": 0}}


def test_sin_confirmar_fallido_no_rompe_el_exit(go):
    bad = case("G-02", confirmado=False, esperado={"serie": "IPC251852", "periodo": "2025-12", "valor": 1.0})
    rc, out, _ = only([case(), bad], go=go)
    assert rc == 0 and out["pasados"] == 1 and out["fallidos"] == 0 and out["sin_confirmar"] == {"pasados": 0, "fallidos": 1}


def test_run_file_con_modelo_version_semilla(go, net):
    rc, out, f = only([case()], "--seed", "7", go=go)
    assert f["model"] == "none" and f["seed"] == 7 and f["server_version"] == "0.1.0"
    assert f["resumen"] == out and f["golden_sha256"] and f["started_at"] and f["casos"][0]["id"] == "G-01"


def test_run_file_semilla_por_defecto_0(go):
    assert only([case()], go=go)[2]["seed"] == 0


# ---------- matriz hostil: exit 3 y 0 llamadas de red

def hostile_cases():
    base = case()
    yield "oraculo http", {**base, "oraculo": "http://www.ine.es/x"}
    yield "oraculo subdominio", {**base, "oraculo": "https://www.ine.es.evil.com/"}
    yield "oraculo otro host", {**base, "oraculo": "https://evil.com/"}
    yield "oraculo vacio", {**base, "oraculo": ""}
    yield "oraculo no str", {**base, "oraculo": None}
    yield "oraculo con espacio", {**base, "oraculo": "https://www.ine.es/a b"}
    yield "tool desconocida", {**base, "llamada": {"tool": "rm", "args": {}}}
    yield "tool no str", {**base, "llamada": {"tool": 1, "args": {}}}
    yield "args no dict", {**base, "llamada": {"tool": "ine_serie", "args": []}}
    yield "id salto de linea", {**base, "id": "G-01\n"}
    yield "id digitos unicode", {**base, "id": "G-０１"}
    yield "confirmado str", {**base, "confirmado": "true"}
    yield "confirmado int", {**base, "confirmado": 1}
    yield "confirmado None", {**base, "confirmado": None}
    yield "tipo desconocido", {**base, "tipo": "otro"}
    yield "pregunta no str", {**base, "pregunta": 3}
    yield "valor bool", {**base, "esperado": {**base["esperado"], "valor": True}}
    yield "valor str", {**base, "esperado": {**base["esperado"], "valor": "1"}}
    yield "valor inf", {**base, "esperado": {**base["esperado"], "valor": float("inf")}}
    yield "valor None", {**base, "esperado": {**base["esperado"], "valor": None}}
    yield "periodo mal", {**base, "esperado": {**base["esperado"], "periodo": "2025-1"}}
    yield "serie con barra", {**base, "esperado": {**base["esperado"], "serie": "../x"}}
    yield "esperado clave extra", {**base, "esperado": {**base["esperado"], "x": 1}}
    yield "esperado vacio", {**base, "esperado": {}}
    yield "ultimos bool", {**base, "llamada": {"tool": "ine_serie", "args": {"cod": "IPC251852", "ultimos": True}}}
    yield "rechazo error raro", rechazo({"tool": "ine_serie", "args": {"cod": "X"}}, "BOOM")
    yield "arg lista", {**base, "llamada": {"tool": "ine_serie", "args": {"cod": ["a"]}}}
    yield "arg anidado", {**base, "llamada": {"tool": "ine_tabla", "args": {"tabla": "1", "filtros": {"a": {"b": "c"}}}}}
    yield "arg float", {**base, "llamada": {"tool": "ine_serie", "args": {"cod": 1.5}}}
    yield "arg None", {**base, "llamada": {"tool": "ine_serie", "args": {"cod": None}}}
    yield "caso no dict", "G-01"
    yield "nota no str", {**base, "nota": 3}


@pytest.mark.parametrize("c", [c for _, c in hostile_cases()], ids=[n for n, _ in hostile_cases()])
def test_golden_hostil_exit_3_sin_red(go, net, c):
    rc, out, files = go([c])
    assert rc == 3 and "error" in out and net.calls == [] and files == []


_RAW = hostile.COMMON + hostile.YAML_ONLY + [("no lista", b"G-01: x\n"), ("yaml roto", b"{")]


@pytest.mark.parametrize("raw", [r for _, r in _RAW], ids=[i for i, _ in _RAW])
def test_golden_forma_invalida_exit_3(go, net, raw):
    rc, out, _ = go(None, raw=raw)
    assert rc == 3 and "error" in out and net.calls == []


@pytest.mark.parametrize("wrong", [v for _, v in hostile.WRONG_TYPES], ids=[i for i, _ in hostile.WRONG_TYPES])
@pytest.mark.parametrize("campo", ["id", "tipo", "pregunta", "oraculo", "llamada", "esperado"])
def test_golden_campo_de_tipo_errado_exit_3(go, net, campo, wrong):
    rc, out, files = go([{**case(), campo: wrong}])
    assert rc == 3 and "error" in out and net.calls == [] and files == []


def test_yaml_nan_y_true_literal(go, net):
    base = yaml.safe_dump([case()], allow_unicode=True)
    for raw in (base.replace("119.942", ".nan"), base.replace("119.942", "true")):
        assert go(None, raw=raw)[0] == 3 and net.calls == []


def test_alias_bomba_bajo_args_rechazada_rapido(go, net):
    raw = ("- id: G-01\n  tipo: valor\n  pregunta: q\n  oraculo: https://www.ine.es/x\n  confirmado: false\n"
           "  esperado: {serie: A, periodo: 2025-01, valor: 1}\n  llamada: {tool: ine_serie, args: {cod: &a [x, x], "
           + ", ".join(f"k{n}: &{n} [{', '.join(['*' + p] * 9)}]" for n, p in zip("bcdefgh", "abcdefg")) + "}}\n")
    rc, out, _ = go(None, raw=raw)
    assert rc == 3 and net.calls == []


def test_ids_duplicados_exit_3(go, net):
    rc, out, _ = go([case(), case()])
    assert rc == 3 and net.calls == []


def test_yes_es_texto_no_booleano(go):
    # decisión D-19: solo `true`/`false` literales son booleanos; `yes` es una cadena y se rechaza
    raw = yaml.safe_dump([case()]).replace("confirmado: true", "confirmado: yes")
    assert go(None, raw=raw)[0] == 3


# ---------- --check

def test_check_sobre_golden_real_exit_0(net, capsys, monkeypatch):
    monkeypatch.setattr(run, "GOLDEN", REAL_GOLDEN)
    assert run.main(["--check"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["valor"] == 12 and out["obsolescencia"] == 4 and out["rechazo"] == 4 and out["total"] >= 20
    assert net.calls == []


def test_check_cuenta_incorrecta_exit_3(go, net):
    assert go([case()], "--check")[0] == 3 and net.calls == []

