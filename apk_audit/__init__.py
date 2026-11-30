"""APK audit framework; business rules are supplied externally."""
__version__ = "0.1.0"

# Verify HTTPS with the OS certificate store (like the browser) instead of
# Python's bundled one, so downloads work behind antivirus/corporate proxies
# that re-sign TLS traffic (otherwise: CERTIFICATE_VERIFY_FAILED).
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

def run(target, **kwargs):
    from .pipeline import run as pipeline_run
    return pipeline_run(target, **kwargs)
