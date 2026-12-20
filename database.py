from sqlalchemy import create_engine, Column, Integer, String, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime

engine = create_engine("sqlite:///./smartusb.db", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class VideoItem(Base):
    __tablename__ = "video_items"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    source_type = Column(String, nullable=False)
    source_url = Column(String, nullable=True)
    server_staging_path = Column(String, nullable=True)
    usb_relative_path = Column(String, nullable=True)
    duration_ms = Column(Integer, default=0)
    order_index = Column(Integer, default=0)
    status = Column(String, default="PENDING")
    error_message = Column(Text, nullable=True)
    added_at = Column(DateTime, default=datetime.utcnow)


class Device(Base):
    __tablename__ = "devices"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    pairing_token = Column(String, unique=True, nullable=False)
    last_seen = Column(DateTime, nullable=True)


Base.metadata.create_all(bind=engine)