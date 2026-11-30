"""Key pair + Certificate Signing Request in the format ZATCA requires for onboarding."""

import base64
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ObjectIdentifier

TEMPLATE_OID = ObjectIdentifier("1.3.6.1.4.1.311.20.2")   # Microsoft certificate template name
REGISTERED_ADDRESS = ObjectIdentifier("2.5.4.26")
TEMPLATE_NAMES = {
    "sandbox": "TSTZATCA-Code-Signing",
    "simulation": "PREZATCA-Code-Signing",
    "production": "ZATCA-Code-Signing",
}


@dataclass
class EGSUnit:
    """Details of this cash register (EGS = e-invoice generation solution)."""
    vat_number: str            # 15 digits
    organization: str          # legal name
    branch: str                # e.g. "Main Branch" (or 10-digit TIN for VAT groups)
    common_name: str           # unique name of this unit, e.g. "DukaanPro-POS-1"
    serial: str                # "1-DukaanPro|2-1.0|3-<uuid>"
    address: str               # short national address of the branch
    industry: str = "Retail"
    invoice_types: str = "0100"  # 0100 = simplified only, 1000 = standard only, 1100 = both


def _printable_string(value: str) -> bytes:
    data = value.encode("ascii")
    return bytes([0x13, len(data)]) + data


def new_private_key() -> str:
    key = ec.generate_private_key(ec.SECP256K1())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def build_csr(egs: EGSUnit, private_key_pem: str, environment: str = "sandbox") -> str:
    """Returns the CSR as ZATCA expects it: base64 of the PEM text."""
    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "SA"),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, egs.branch),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, egs.organization),
        x509.NameAttribute(NameOID.COMMON_NAME, egs.common_name),
    ])
    san = x509.SubjectAlternativeName([x509.DirectoryName(x509.Name([
        x509.NameAttribute(NameOID.SURNAME, egs.serial),
        x509.NameAttribute(NameOID.USER_ID, egs.vat_number),
        x509.NameAttribute(NameOID.TITLE, egs.invoice_types),
        x509.NameAttribute(REGISTERED_ADDRESS, egs.address),
        x509.NameAttribute(NameOID.BUSINESS_CATEGORY, egs.industry),
    ]))])
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(subject)
        .add_extension(x509.UnrecognizedExtension(
            TEMPLATE_OID, _printable_string(TEMPLATE_NAMES[environment])), critical=False)
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = csr.public_bytes(serialization.Encoding.PEM)
    return base64.b64encode(pem).decode()
