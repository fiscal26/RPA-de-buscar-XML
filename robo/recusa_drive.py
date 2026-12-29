"""O que a recusa do Google Drive pede de quem cuida. Só biblioteca padrão: a rotina de cópia do servidor também usa."""
import re

# espaço, ou o limite de itens da conta, da pasta ou do drive compartilhado
_SEM_ESPACO = re.compile(r"storageQuotaExceeded|storage quota has been exceeded|(?:FileLimit|ItemCreationLimit|NonRootLimit)Exceeded")
_SEM_AUTORIZACAO = re.compile(r"invalid_grant|empty token found|expired or revoked|Invalid Credentials|authError|insufficient\w*Permissions"
                              r"|invalid_client|unauthorized_client|deleted_client|accessNotConfigured"
                              r"|didn't find section in config file")


def motivo_da_recusa(texto: str) -> str:
    """Espaço, renovar o acesso ou só esperar. O texto, que é a resposta do Drive ou o que o rclone escreveu, não sai daqui."""
    if "no space left on device" in texto:  # é o disco do servidor
        return "inesperada"
    return "sem_espaco" if _SEM_ESPACO.search(texto) else "sem_autorizacao" if _SEM_AUTORIZACAO.search(texto) else "drive_fora"
