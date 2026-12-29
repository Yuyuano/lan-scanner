#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据库模型
"""

from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker

Base = declarative_base()


class Device(Base):
    """设备表"""
    __tablename__ = 'devices'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    ip = Column(String(50), unique=True, nullable=False, index=True)
    mac = Column(String(50), nullable=True, index=True)
    hostname = Column(String(255), nullable=True)
    vendor = Column(String(100), nullable=True)
    device_type = Column(String(50), nullable=True)
    os_guess = Column(String(100), nullable=True)
    first_seen = Column(DateTime, default=datetime.now)
    last_seen = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    is_active = Column(Boolean, default=True)
    notes = Column(Text, nullable=True)
    
    # 关系
    scan_results = relationship("ScanResult", back_populates="device")
    ports = relationship("DevicePort", back_populates="device")
    
    def __repr__(self):
        return f"<Device(ip='{self.ip}', mac='{self.mac}', vendor='{self.vendor}')>"
    
    def to_dict(self):
        return {
            'id': self.id,
            'ip': self.ip,
            'mac': self.mac,
            'hostname': self.hostname,
            'vendor': self.vendor,
            'device_type': self.device_type,
            'os_guess': self.os_guess,
            'first_seen': self.first_seen.isoformat() if self.first_seen else None,
            'last_seen': self.last_seen.isoformat() if self.last_seen else None,
            'is_active': self.is_active,
            'notes': self.notes,
        }


class DevicePort(Base):
    """设备端口表"""
    __tablename__ = 'device_ports'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(Integer, ForeignKey('devices.id'), nullable=False)
    port = Column(Integer, nullable=False)
    service = Column(String(100), nullable=True)
    state = Column(String(20), default='open')
    first_seen = Column(DateTime, default=datetime.now)
    last_seen = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    
    # 关系
    device = relationship("Device", back_populates="ports")
    
    def __repr__(self):
        return f"<DevicePort(port={self.port}, service='{self.service}')>"
    
    def to_dict(self):
        return {
            'id': self.id,
            'device_id': self.device_id,
            'port': self.port,
            'service': self.service,
            'state': self.state,
            'first_seen': self.first_seen.isoformat() if self.first_seen else None,
            'last_seen': self.last_seen.isoformat() if self.last_seen else None,
        }


class ScanResult(Base):
    """扫描结果表"""
    __tablename__ = 'scan_results'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_id = Column(Integer, ForeignKey('scan_history.id'), nullable=False)
    device_id = Column(Integer, ForeignKey('devices.id'), nullable=False)
    is_alive = Column(Boolean, default=True)
    response_time = Column(Integer, nullable=True)  # 毫秒
    open_ports = Column(Text, nullable=True)  # JSON格式
    scan_time = Column(DateTime, default=datetime.now)
    
    # 关系
    scan = relationship("ScanHistory", back_populates="results")
    device = relationship("Device", back_populates="scan_results")
    
    def __repr__(self):
        return f"<ScanResult(device_id={self.device_id}, is_alive={self.is_alive})>"
    
    def to_dict(self):
        return {
            'id': self.id,
            'scan_id': self.scan_id,
            'device_id': self.device_id,
            'is_alive': self.is_alive,
            'response_time': self.response_time,
            'open_ports': self.open_ports,
            'scan_time': self.scan_time.isoformat() if self.scan_time else None,
        }


class ScanHistory(Base):
    """扫描历史表"""
    __tablename__ = 'scan_history'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_time = Column(DateTime, default=datetime.now)
    network = Column(String(100), nullable=False)
    total_devices = Column(Integer, default=0)
    active_devices = Column(Integer, default=0)
    new_devices = Column(Integer, default=0)
    duration = Column(Integer, nullable=True)  # 秒
    status = Column(String(20), default='completed')
    notes = Column(Text, nullable=True)
    
    # 关系
    results = relationship("ScanResult", back_populates="scan")
    
    def __repr__(self):
        return f"<ScanHistory(scan_time='{self.scan_time}', network='{self.network}')>"
    
    def to_dict(self):
        return {
            'id': self.id,
            'scan_time': self.scan_time.isoformat() if self.scan_time else None,
            'network': self.network,
            'total_devices': self.total_devices,
            'active_devices': self.active_devices,
            'new_devices': self.new_devices,
            'duration': self.duration,
            'status': self.status,
            'notes': self.notes,
        }


class AlertRule(Base):
    """告警规则表"""
    __tablename__ = 'alert_rules'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    rule_type = Column(String(50), nullable=False)  # device_online, device_offline, new_device, port_change
    is_enabled = Column(Boolean, default=True)
    conditions = Column(Text, nullable=True)  # JSON格式
    actions = Column(Text, nullable=True)  # JSON格式
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    
    def __repr__(self):
        return f"<AlertRule(name='{self.name}', type='{self.rule_type}')>"
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'rule_type': self.rule_type,
            'is_enabled': self.is_enabled,
            'conditions': self.conditions,
            'actions': self.actions,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class AlertLog(Base):
    """告警日志表"""
    __tablename__ = 'alert_logs'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_id = Column(Integer, ForeignKey('alert_rules.id'), nullable=True)
    device_id = Column(Integer, ForeignKey('devices.id'), nullable=True)
    alert_type = Column(String(50), nullable=False)
    message = Column(Text, nullable=False)
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.now)
    
    def __repr__(self):
        return f"<AlertLog(type='{self.alert_type}', message='{self.message[:50]}')>"
    
    def to_dict(self):
        return {
            'id': self.id,
            'rule_id': self.rule_id,
            'device_id': self.device_id,
            'alert_type': self.alert_type,
            'message': self.message,
            'is_read': self.is_read,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }
