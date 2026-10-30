# Arquitetura da aplicação

O desenho da camada que fica entre o FastAPI e os repositórios está em [servicos.md](servicos.md).

A sessão continua em `app/persistencia.py`. O acesso às tabelas continua em `app/repositorios/`. Validação e erros da API continuam em [validacao-e-erros.md](../validacao-e-erros.md).
