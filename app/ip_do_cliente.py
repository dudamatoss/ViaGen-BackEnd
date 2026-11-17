"""IP do cliente final, visto pela API (R1 do Lote D).

O Next.js (BFF) chama a API pelo servidor, então a conexão sempre vem do IP dele.
Para limitar por IP, o BFF repete o IP do navegador no cabeçalho
`X-Viagen-IP-Cliente`. A API **só aceita o cabeçalho quando a conexão vem de um proxy
confiável** (`VIAGEN_PROXIES_CONFIAVEIS`, padrão 127.0.0.1 e ::1). Vinda de qualquer outro
endereço, ele é ignorado e vale o IP da conexão, para ninguém trocar de IP à vontade.

R1 (Rodada 4): conexão de proxy confiável **sem** cabeçalho válido (ausente, vazio ou que não é IP)
tem IP **desconhecido** (`SEM_IP`), nunca o IP do proxy: senão todos os usuários caem na mesma chave.
O limitador pula, para `SEM_IP`, o balde de cadastro por IP e o atraso de login por e-mail+IP.
"""

import ipaddress

from fastapi import Request

from app.configuracao import Limites, redes_confiaveis
from app.seguranca import registrar_evento

CABECALHO_IP_DO_CLIENTE = "X-Viagen-IP-Cliente"
SEM_IP = "desconhecido"

_avisou_cabecalho_ignorado = False  # um aviso por processo, para não encher o log


def _avisar_cabecalho_ignorado() -> None:
    """O8: `X-Viagen-IP-Cliente` chegou de conexão não confiável. Sinal de `VIAGEN_PROXIES_CONFIAVEIS`
    errada (o BFF não está na lista) ou de alguém forjando o cabeçalho. Sem IP e sem dado pessoal."""

    global _avisou_cabecalho_ignorado
    if not _avisou_cabecalho_ignorado:
        _avisou_cabecalho_ignorado = True
        registrar_evento("ip_do_cliente_ignorado", motivo="conexao_nao_confiavel", unico_por_processo="sim")


def _ip_valido(texto: str) -> str | None:
    try:
        endereco = ipaddress.ip_address(texto.strip())
    except ValueError:
        return None
    if isinstance(endereco, ipaddress.IPv6Address) and endereco.ipv4_mapped is not None:
        endereco = endereco.ipv4_mapped
    return str(endereco)


def _chave_do_ip(ip: str) -> str:
    """Chave dos limites. IPv6 vale pela rede /64 (O8): quem recebe um /64 inteiro troca de
    endereço à vontade dentro dele, e o /64 é o que um assinante costuma ter. IPv4 fica como está."""

    endereco = ipaddress.ip_address(ip)
    if isinstance(endereco, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f"{endereco}/64", strict=False))
    return ip


def ip_do_cliente(pedido: Request, limites: Limites) -> str:
    """IP usado como chave dos limites. Nunca levanta erro e nunca é gravado em log."""

    conexao = pedido.client.host if pedido.client else None
    origem = _ip_valido(conexao) if conexao else None
    if origem is None:
        return conexao or SEM_IP  # valor que não é IP (conexão estranha): usado como está
    confiavel = any(ipaddress.ip_address(origem) in rede for rede in redes_confiaveis(limites.viagen_proxies_confiaveis))
    if confiavel:
        valido = _ip_valido(pedido.headers.get(CABECALHO_IP_DO_CLIENTE) or "")
        return _chave_do_ip(valido) if valido is not None else SEM_IP
    if pedido.headers.get(CABECALHO_IP_DO_CLIENTE):
        _avisar_cabecalho_ignorado()
    return _chave_do_ip(origem)  # conexão direta de IP não confiável: o cabeçalho é ignorado
