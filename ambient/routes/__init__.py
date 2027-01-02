"""Routes HTTP réparties par domaine (#254).

Chaque module expose un ``APIRouter`` monté par ``ambient.api`` qui conserve
le point de montage commun (middlewares, authentification, contrat OpenAPI).
"""
