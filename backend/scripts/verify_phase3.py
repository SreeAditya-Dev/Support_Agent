"""Verification script for Phase 3 completion.

Checks that all Phase 3 components are in place and working.
Run from backend directory: python scripts/verify_phase3.py
"""

import sys
from pathlib import Path


def check_file_exists(path: Path, name: str) -> bool:
    """Check if a file exists and report."""
    exists = path.exists()
    status = "[OK]" if exists else "[FAIL]"
    print(f"{status} {name}: {path}")
    return exists


def check_import(module: str, name: str) -> bool:
    """Check if a module can be imported."""
    try:
        __import__(module)
        print(f"[OK] {name}: {module}")
        return True
    except ImportError as e:
        print(f"[FAIL] {name}: {module} - {e}")
        return False


def main() -> int:
    """Run all verification checks."""
    print("=" * 70)
    print("Phase 3 Verification")
    print("=" * 70)
    
    checks_passed = 0
    checks_total = 0
    
    # 1. Core files
    print("\n1. Core Files")
    print("-" * 70)
    core_files = [
        (Path("app/core/crypto.py"), "Crypto module"),
        (Path("app/repositories/credentials.py"), "Credentials repository"),
        (Path("app/repositories/bindings.py"), "Bindings repository"),
        (Path("app/services/resolver.py"), "Model resolver"),
        (Path("app/services/budget.py"), "Budget service"),
        (Path("app/providers/openai_compatible.py"), "OpenAI-compatible provider"),
    ]
    
    for path, name in core_files:
        checks_total += 1
        if check_file_exists(path, name):
            checks_passed += 1
    
    # 2. Migration
    print("\n2. Migration")
    print("-" * 70)
    checks_total += 1
    if check_file_exists(Path("alembic/versions/0010_provider_configuration.py"), "Migration 0010"):
        checks_passed += 1
    
    # 3. Tests
    print("\n3. Tests")
    print("-" * 70)
    test_files = [
        (Path("tests/test_crypto.py"), "Crypto tests"),
        (Path("tests/test_phase3_integration.py"), "Integration tests"),
    ]
    
    for path, name in test_files:
        checks_total += 1
        if check_file_exists(path, name):
            checks_passed += 1
    
    # 4. Documentation
    print("\n4. Documentation")
    print("-" * 70)
    checks_total += 1
    if check_file_exists(Path("../docs/PHASE3_COMPLETION.md"), "Phase 3 completion doc"):
        checks_passed += 1
    
    # 5. Imports
    print("\n5. Module Imports")
    print("-" * 70)
    modules = [
        ("app.core.crypto", "Crypto module"),
        ("app.repositories.credentials", "Credentials repository"),
        ("app.repositories.bindings", "Bindings repository"),
        ("app.services.resolver", "Model resolver"),
        ("app.services.budget", "Budget service"),
        ("app.providers.openai_compatible", "OpenAI-compatible provider"),
    ]
    
    for module, name in modules:
        checks_total += 1
        if check_import(module, name):
            checks_passed += 1
    
    # 6. Domain models
    print("\n6. Domain Models")
    print("-" * 70)
    try:
        from app.domain.models import ModelBinding, ProviderCredential
        
        checks_total += 2
        print("[OK] ProviderCredential model")
        checks_passed += 1
        print("[OK] ModelBinding model")
        checks_passed += 1
    except ImportError as e:
        checks_total += 2
        print(f"[FAIL] Domain models: {e}")
    
    # Summary
    print("\n" + "=" * 70)
    print(f"Results: {checks_passed}/{checks_total} checks passed")
    print("=" * 70)
    
    if checks_passed == checks_total:
        print("\n[SUCCESS] Phase 3 verification PASSED - all components in place!")
        return 0
    else:
        print(f"\n[FAILURE] Phase 3 verification FAILED - {checks_total - checks_passed} checks failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
