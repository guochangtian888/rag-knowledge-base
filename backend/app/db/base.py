""""  SQLAlchemy 2.0声明式基类。所有ORM模型都继承BASE"""

from sqlalchemy.orm import DeclarativeBase

class Base(DeclarativeBase):
    pass