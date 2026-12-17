import ssl


def vehicle_context(pki):
    """Use the EV identity for mutual TLS. The OEM provisioning key is for contract installation."""
    certs = pki / 'certs'
    keys = pki / 'private_keys'
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.set_ecdh_curve('secp521r1')
    context.check_hostname = False
    context.load_verify_locations(cafile=str(certs / 'v2gRootCACert.pem'))
    context.load_cert_chain(certfile=str(certs / 'vehicleCertChain.pem'), keyfile=str(keys / 'vehicleLeaf.key'),
                            password=(keys / 'oemLeafPassword.txt').read_text().strip())
    return context
