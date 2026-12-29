#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据库管理器
"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, func
from sqlalchemy.orm import Session, sessionmaker

from ..utils.i18n import t
from ..utils.logger import setup_logger
from .models import (
    AlertLog,
    AlertRule,
    Base,
    Device,
    DevicePort,
    ScanHistory,
    ScanResult,
)

logger = setup_logger(__name__)


class DatabaseManager:
    """数据库管理器"""
    
    def __init__(self, db_url: str = "sqlite:///./data/lan_scanner.db"):
        """
        初始化数据库管理器
        
        Args:
            db_url: 数据库连接URL
        """
        self.engine = create_engine(db_url, echo=False)
        self.Session = sessionmaker(bind=self.engine)
        
        # 创建表
        Base.metadata.create_all(self.engine)
        logger.info(t("数据库初始化完成: {url}", "Database initialized: {url}", url=db_url))
    
    def get_session(self) -> Session:
        """获取数据库会话"""
        return self.Session()
    
    # ==================== 设备操作 ====================
    
    def add_device(self, device_data: Dict[str, Any]) -> Device:
        """
        添加设备
        
        Args:
            device_data: 设备数据
            
        Returns:
            Device: 设备对象
        """
        with self.get_session() as session:
            # 检查是否已存在
            existing = session.query(Device).filter_by(ip=device_data['ip']).first()
            
            if existing:
                # 更新现有设备
                for key, value in device_data.items():
                    if hasattr(existing, key):
                        setattr(existing, key, value)
                existing.last_seen = datetime.now()
                existing.is_active = True
                device = existing
            else:
                # 创建新设备
                device = Device(**device_data)
                session.add(device)
            
            session.commit()
            session.refresh(device)
            return device
    
    def get_device(self, ip: str) -> Optional[Device]:
        """
        获取设备
        
        Args:
            ip: IP地址
            
        Returns:
            Optional[Device]: 设备对象
        """
        with self.get_session() as session:
            return session.query(Device).filter_by(ip=ip).first()
    
    def get_device_by_id(self, device_id: int) -> Optional[Device]:
        """
        通过ID获取设备
        
        Args:
            device_id: 设备ID
            
        Returns:
            Optional[Device]: 设备对象
        """
        with self.get_session() as session:
            return session.query(Device).filter_by(id=device_id).first()
    
    def get_all_devices(self, active_only: bool = False) -> List[Device]:
        """
        获取所有设备
        
        Args:
            active_only: 是否只返回活跃设备
            
        Returns:
            List[Device]: 设备列表
        """
        with self.get_session() as session:
            query = session.query(Device)
            if active_only:
                query = query.filter_by(is_active=True)
            return query.order_by(Device.ip).all()
    
    def update_device(self, ip: str, data: Dict[str, Any]) -> Optional[Device]:
        """
        更新设备
        
        Args:
            ip: IP地址
            data: 更新数据
            
        Returns:
            Optional[Device]: 设备对象
        """
        with self.get_session() as session:
            device = session.query(Device).filter_by(ip=ip).first()
            if device:
                for key, value in data.items():
                    if hasattr(device, key):
                        setattr(device, key, value)
                device.last_seen = datetime.now()
                session.commit()
                session.refresh(device)
            return device
    
    def delete_device(self, ip: str) -> bool:
        """
        删除设备
        
        Args:
            ip: IP地址
            
        Returns:
            bool: 是否成功
        """
        with self.get_session() as session:
            device = session.query(Device).filter_by(ip=ip).first()
            if device:
                session.delete(device)
                session.commit()
                return True
            return False
    
    def mark_device_inactive(self, ip: str) -> bool:
        """
        标记设备为不活跃
        
        Args:
            ip: IP地址
            
        Returns:
            bool: 是否成功
        """
        with self.get_session() as session:
            device = session.query(Device).filter_by(ip=ip).first()
            if device:
                device.is_active = False
                session.commit()
                return True
            return False
    
    # ==================== 端口操作 ====================
    
    def add_port(self, device_id: int, port: int, service: str = None) -> DevicePort:
        """
        添加端口
        
        Args:
            device_id: 设备ID
            port: 端口号
            service: 服务名称
            
        Returns:
            DevicePort: 端口对象
        """
        with self.get_session() as session:
            # 检查是否已存在
            existing = session.query(DevicePort).filter_by(
                device_id=device_id, port=port
            ).first()
            
            if existing:
                existing.last_seen = datetime.now()
                if service:
                    existing.service = service
                port_obj = existing
            else:
                port_obj = DevicePort(
                    device_id=device_id,
                    port=port,
                    service=service
                )
                session.add(port_obj)
            
            session.commit()
            session.refresh(port_obj)
            return port_obj
    
    def get_device_ports(self, device_id: int) -> List[DevicePort]:
        """
        获取设备端口
        
        Args:
            device_id: 设备ID
            
        Returns:
            List[DevicePort]: 端口列表
        """
        with self.get_session() as session:
            return session.query(DevicePort).filter_by(device_id=device_id).all()
    
    # ==================== 扫描历史操作 ====================
    
    def add_scan_history(self, network: str, total_devices: int, active_devices: int, 
                         new_devices: int = 0, duration: int = None) -> ScanHistory:
        """
        添加扫描历史
        
        Args:
            network: 网络
            total_devices: 总设备数
            active_devices: 活跃设备数
            new_devices: 新设备数
            duration: 扫描耗时
            
        Returns:
            ScanHistory: 扫描历史对象
        """
        with self.get_session() as session:
            history = ScanHistory(
                network=network,
                total_devices=total_devices,
                active_devices=active_devices,
                new_devices=new_devices,
                duration=duration
            )
            session.add(history)
            session.commit()
            session.refresh(history)
            return history
    
    def get_scan_history(self, limit: int = 100) -> List[ScanHistory]:
        """
        获取扫描历史
        
        Args:
            limit: 返回数量
            
        Returns:
            List[ScanHistory]: 扫描历史列表
        """
        with self.get_session() as session:
            return session.query(ScanHistory).order_by(
                ScanHistory.scan_time.desc()
            ).limit(limit).all()
    
    # ==================== 告警操作 ====================
    
    def add_alert_rule(self, rule_data: Dict[str, Any]) -> AlertRule:
        """
        添加告警规则
        
        Args:
            rule_data: 规则数据
            
        Returns:
            AlertRule: 告警规则对象
        """
        with self.get_session() as session:
            rule = AlertRule(**rule_data)
            session.add(rule)
            session.commit()
            session.refresh(rule)
            return rule
    
    def get_alert_rules(self, enabled_only: bool = False) -> List[AlertRule]:
        """
        获取告警规则
        
        Args:
            enabled_only: 是否只返回启用的规则
            
        Returns:
            List[AlertRule]: 告警规则列表
        """
        with self.get_session() as session:
            query = session.query(AlertRule)
            if enabled_only:
                query = query.filter_by(is_enabled=True)
            return query.all()
    
    def add_alert_log(self, alert_type: str, message: str, 
                      rule_id: int = None, device_id: int = None) -> AlertLog:
        """
        添加告警日志
        
        Args:
            alert_type: 告警类型
            message: 告警消息
            rule_id: 规则ID
            device_id: 设备ID
            
        Returns:
            AlertLog: 告警日志对象
        """
        with self.get_session() as session:
            log = AlertLog(
                alert_type=alert_type,
                message=message,
                rule_id=rule_id,
                device_id=device_id
            )
            session.add(log)
            session.commit()
            session.refresh(log)
            return log
    
    def get_alert_logs(self, limit: int = 100, unread_only: bool = False) -> List[AlertLog]:
        """
        获取告警日志
        
        Args:
            limit: 返回数量
            unread_only: 是否只返回未读
            
        Returns:
            List[AlertLog]: 告警日志列表
        """
        with self.get_session() as session:
            query = session.query(AlertLog)
            if unread_only:
                query = query.filter_by(is_read=False)
            return query.order_by(AlertLog.created_at.desc()).limit(limit).all()
    
    def mark_alert_read(self, alert_id: int) -> bool:
        """
        标记告警为已读
        
        Args:
            alert_id: 告警ID
            
        Returns:
            bool: 是否成功
        """
        with self.get_session() as session:
            log = session.query(AlertLog).filter_by(id=alert_id).first()
            if log:
                log.is_read = True
                session.commit()
                return True
            return False
    
    # ==================== 统计操作 ====================
    
    def get_device_count(self, active_only: bool = False) -> int:
        """
        获取设备数量
        
        Args:
            active_only: 是否只计算活跃设备
            
        Returns:
            int: 设备数量
        """
        with self.get_session() as session:
            query = session.query(Device)
            if active_only:
                query = query.filter_by(is_active=True)
            return query.count()
    
    def get_device_type_stats(self) -> Dict[str, int]:
        """
        获取设备类型统计
        
        Returns:
            Dict: 类型 -> 数量
        """
        with self.get_session() as session:
            results = session.query(
                Device.device_type,
                func.count(Device.id)
            ).group_by(Device.device_type).all()
            
            return {rtype: count for rtype, count in results}
    
    def get_vendor_stats(self) -> Dict[str, int]:
        """
        获取厂商统计
        
        Returns:
            Dict: 厂商 -> 数量
        """
        with self.get_session() as session:
            results = session.query(
                Device.vendor,
                func.count(Device.id)
            ).group_by(Device.vendor).all()
            
            return {vendor: count for vendor, count in results}
    
    def cleanup_old_data(self, days: int = 30):
        """
        清理旧数据
        
        Args:
            days: 保留天数
        """
        from datetime import timedelta
        
        cutoff_date = datetime.now() - timedelta(days=days)
        
        with self.get_session() as session:
            # 清理旧的扫描结果
            session.query(ScanResult).filter(
                ScanResult.scan_time < cutoff_date
            ).delete()
            
            # 清理旧的扫描历史
            session.query(ScanHistory).filter(
                ScanHistory.scan_time < cutoff_date
            ).delete()
            
            # 清理旧的告警日志
            session.query(AlertLog).filter(
                AlertLog.created_at < cutoff_date
            ).delete()
            
            session.commit()
            logger.info(t("已清理 {days} 天前的旧数据", "Purged data older than {days} day(s)", days=days))
