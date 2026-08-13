from __future__ import annotations

from noxflow_probe.models import ProbeError


def map_error(error: BaseException) -> ProbeError:
    text = str(error)
    lowered = text.lower()
    if "unsupported url" in lowered or "is not a valid url" in lowered:
        return ProbeError("invalid_url", "A URL informada e invalida ou nao suportada.", text)
    if "private video" in lowered or "sign in" in lowered:
        return ProbeError(
            "access_denied", "O conteudo exige acesso que esta prova nao utiliza.", text
        )
    if "video unavailable" in lowered or "not available" in lowered:
        return ProbeError("unavailable", "O conteudo nao esta disponivel.", text)
    if "legenda solicitada nao foi produzida" in lowered or "no subtitles" in lowered:
        return ProbeError("subtitle_unavailable", "O video nao possui a legenda solicitada.", text)
    if "timed out" in lowered or "timeout" in lowered:
        return ProbeError("timeout", "A operacao excedeu o tempo limite.", text)
    if any(term in lowered for term in ("name resolution", "connection", "network")):
        return ProbeError("network", "Nao foi possivel acessar a origem pela rede.", text)
    if isinstance(error, KeyboardInterrupt):
        return ProbeError(
            "interrupted", "Operacao interrompida; arquivos parciais retomaveis foram preservados."
        )
    return ProbeError("unexpected", "A operacao falhou. Use --debug para detalhes tecnicos.", text)
