"""Domain rules that are not HTTP concerns.

Stage 5 introduces this package for working-day maths and the leave-request
rules. Routers stay thin: they resolve identity, load rows, and translate
domain failures into the uniform error body; the rules themselves live here so
they can be tested without a client.
"""
