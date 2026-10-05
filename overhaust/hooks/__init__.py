"""Hook scripts shipped inside the wheel.

The checkout copies live in ``scripts/integrations/``. Hatch force-includes
those files next to this module so ``importlib.resources`` can find them
after ``pip install``.
"""
