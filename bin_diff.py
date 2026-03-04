#!/usr/bin/env python3
"""
二进制文件对比工具

功能：
- 对比两个二进制文件的差异
- 支持智能跳转：发现差异后向后搜索同步点
- 跳转超过 8192 字节未找到同步点则认为该区域为差异

使用方法：
    python bin_diff.py file1.bin file2.bin
    python bin_diff.py file1.bin file2.bin -o diff_report.txt
"""

import sys
import argparse
from dataclasses import dataclass
from typing import List, Tuple, Optional
from pathlib import Path


@dataclass
class DiffBlock:
    """差异块信息"""
    file1_offset: int      # 文件 1 的起始偏移
    file2_offset: int      # 文件 2 的起始偏移
    length: int            # 差异长度
    file1_data: bytes      # 文件 1 的数据（可选，仅记录前 64 字节用于预览）
    file2_data: bytes      # 文件 2 的数据（可选）
    is_skip: bool = False  # 是否因跳转超限而标记为差异


@dataclass
class SyncPoint:
    """同步点信息"""
    file1_offset: int
    file2_offset: int
    length: int  # 连续相同的长度


def read_file_in_chunks(path: Path, chunk_size: int = 8192):
    """分块读取文件，节省内存"""
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            yield chunk


def find_sync_point(
    data1: bytes, 
    start1: int, 
    data2: bytes, 
    start2: int,
    max_skip: int = 8192,
    min_match: int = 16,
    verify_length: int = 64
) -> Optional[Tuple[int, int]]:
    """
    从差异点开始向后搜索同步点
    策略：优先搜索总跳转距离最小的同步点，找到后验证更多字节确保准确性
    
    Args:
        data1: 文件 1 的数据
        start1: 文件 1 的当前偏移
        data2: 文件 2 的数据
        start2: 文件 2 的当前偏移
        max_skip: 最大跳转字节数
        min_match: 最小匹配长度（连续多少字节相同才认为是同步点）
        verify_length: 验证长度（找到匹配后额外验证多少字节）
    
    Returns:
        (skip1, skip2) 跳转字节数，如果未找到返回 None
    """
    candidates = []
    
    # 搜索所有可能的跳转组合，按总跳转距离排序
    for total_skip in range(2, max_skip * 2 + 1):
        for skip1 in range(max(0, total_skip - max_skip), min(max_skip, total_skip) + 1):
            skip2 = total_skip - skip1
            if skip2 < 0 or skip2 > max_skip:
                continue
            
            if skip1 == 0 and skip2 == 0:
                continue  # 已经检查过当前位置
            
            # 检查是否有足够的剩余数据
            if start1 + skip1 + min_match > len(data1):
                continue
            if start2 + skip2 + min_match > len(data2):
                continue
            
            # 初步检查：min_match 字节匹配
            if data1[start1 + skip1:start1 + skip1 + min_match] == \
               data2[start2 + skip2:start2 + skip2 + min_match]:
                candidates.append((skip1, skip2, total_skip))
        
        # 如果当前总跳转距离找到候选，且验证通过就返回
        if candidates:
            # 按总跳转距离排序
            candidates.sort(key=lambda x: x[2])
            
            for skip1, skip2, _ in candidates:
                # 额外验证：检查更多字节确保不是偶然匹配
                verify_end1 = start1 + skip1 + verify_length
                verify_end2 = start2 + skip2 + verify_length
                
                if verify_end1 <= len(data1) and verify_end2 <= len(data2):
                    if data1[start1 + skip1:verify_end1] == data2[start2 + skip2:verify_end2]:
                        return (skip1, skip2)
                else:
                    # 数据不足时，至少保证 min_match 匹配
                    return (skip1, skip2)
            
            # 所有候选验证失败，清空继续搜索更大的跳转距离
            candidates = []
    
    return None


def compare_binary_files(
    file1_path: Path, 
    file2_path: Path,
    max_skip: int = 8192,
    min_match: int = 16,
    chunk_size: int = 8192
) -> List[DiffBlock]:
    """
    对比两个二进制文件
    
    Args:
        file1_path: 文件 1 路径
        file2_path: 文件 2 路径
        max_skip: 最大跳转字节数
        min_match: 最小匹配长度
        chunk_size: 读取块大小
    
    Returns:
        差异块列表
    """
    # 读取文件内容
    with open(file1_path, 'rb') as f1:
        data1 = f1.read()
    
    with open(file2_path, 'rb') as f2:
        data2 = f2.read()
    
    diff_blocks: List[DiffBlock] = []
    pos1 = 0
    pos2 = 0
    
    print(f"文件 1: {file1_path} ({len(data1)} 字节)")
    print(f"文件 2: {file2_path} ({len(data2)} 字节)")
    print(f"最大跳转：{max_skip} 字节")
    print(f"最小匹配：{min_match} 字节")
    print("-" * 60)
    
    while pos1 < len(data1) or pos2 < len(data2):
        # 如果任一文件已结束
        if pos1 >= len(data1) or pos2 >= len(data2):
            # 剩余部分都是差异
            remaining1 = len(data1) - pos1
            remaining2 = len(data2) - pos2
            
            if remaining1 > 0 or remaining2 > 0:
                diff_blocks.append(DiffBlock(
                    file1_offset=pos1,
                    file2_offset=pos2,
                    length=max(remaining1, remaining2),
                    file1_data=data1[pos1:pos1+64] if remaining1 > 0 else b'',
                    file2_data=data2[pos2:pos2+64] if remaining2 > 0 else b'',
                    is_skip=(remaining1 > max_skip or remaining2 > max_skip)
                ))
            break
        
        # 比较当前字节
        if data1[pos1] == data2[pos2]:
            pos1 += 1
            pos2 += 1
        else:
            # 发现差异，开始搜索同步点
            diff_start1 = pos1
            diff_start2 = pos2
            
            # 在有限范围内搜索同步点
            sync_result = find_sync_point(
                data1, pos1,
                data2, pos2,
                max_skip=max_skip,
                min_match=min_match
            )
            
            if sync_result:
                skip1, skip2 = sync_result
                
                # 检查跳转是否超限
                if skip1 > max_skip or skip2 > max_skip:
                    # 跳转超限，标记为差异
                    actual_skip = max(skip1, skip2)
                    diff_blocks.append(DiffBlock(
                        file1_offset=diff_start1,
                        file2_offset=diff_start2,
                        length=actual_skip,
                        file1_data=data1[diff_start1:diff_start1+64],
                        file2_data=data2[diff_start2:diff_start2+64],
                        is_skip=True
                    ))
                    pos1 = diff_start1 + actual_skip
                    pos2 = diff_start2 + actual_skip
                else:
                    # 找到同步点，记录差异
                    diff_length1 = skip1
                    diff_length2 = skip2
                    
                    # 记录差异块
                    diff_blocks.append(DiffBlock(
                        file1_offset=diff_start1,
                        file2_offset=diff_start2,
                        length=max(diff_length1, diff_length2),
                        file1_data=data1[diff_start1:diff_start1+min(diff_length1, 64)],
                        file2_data=data2[diff_start2:diff_start2+min(diff_length2, 64)],
                        is_skip=False
                    ))
                    
                    # 跳转到同步点
                    pos1 = diff_start1 + skip1
                    pos2 = diff_start2 + skip2
            else:
                # 未找到同步点，将 max_skip 范围标记为差异
                skip_length = min(max_skip, len(data1) - pos1, len(data2) - pos2)
                if skip_length == 0:
                    skip_length = 1  # 至少前进 1 字节避免死循环
                
                diff_blocks.append(DiffBlock(
                    file1_offset=pos1,
                    file2_offset=pos2,
                    length=skip_length,
                    file1_data=data1[pos1:pos1+64],
                    file2_data=data2[pos2:pos2+64],
                    is_skip=True
                ))
                pos1 += skip_length
                pos2 += skip_length
    
    return diff_blocks


def format_hex(data: bytes, offset: int = 0) -> str:
    """格式化十六进制显示"""
    lines = []
    for i in range(0, min(len(data), 64), 16):
        hex_part = ' '.join(f'{b:02x}' for b in data[i:i+16])
        ascii_part = ''.join(chr(b) if 32 <= b < 127 else '.' for b in data[i:i+16])
        lines.append(f'{offset+i:08x}: {hex_part:<48} {ascii_part}')
    return '\n'.join(lines)


def print_report(diff_blocks: List[DiffBlock], total_size1: int, total_size2: int):
    """打印对比报告"""
    print("\n" + "=" * 60)
    print("差异报告")
    print("=" * 60)
    
    if not diff_blocks:
        print("✓ 两个文件完全相同")
        return
    
    print(f"共发现 {len(diff_blocks)} 处差异:\n")
    
    total_diff_bytes = 0
    for i, block in enumerate(diff_blocks, 1):
        skip_flag = " [跳转超限]" if block.is_skip else ""
        print(f"差异 #{i}{skip_flag}")
        print(f"  文件 1 偏移：0x{block.file1_offset:08x} ({block.file1_offset})")
        print(f"  文件 2 偏移：0x{block.file2_offset:08x} ({block.file2_offset})")
        print(f"  差异长度：{block.length} 字节")
        
        if block.file1_data:
            print(f"  文件 1 数据预览:")
            print(f"    {format_hex(block.file1_data, block.file1_offset)}")
        
        if block.file2_data:
            print(f"  文件 2 数据预览:")
            print(f"    {format_hex(block.file2_data, block.file2_offset)}")
        
        total_diff_bytes += block.length
        print()
    
    # 统计信息
    print("=" * 60)
    print("统计信息")
    print("=" * 60)
    print(f"文件 1 总大小：{total_size1} 字节")
    print(f"文件 2 总大小：{total_size2} 字节")
    print(f"差异块数量：{len(diff_blocks)}")
    print(f"差异总字节数：{total_diff_bytes}")
    print(f"相似度：{(1 - total_diff_bytes / max(total_size1, total_size2)) * 100:.2f}%")


def save_report(
    diff_blocks: List[DiffBlock], 
    output_path: Path,
    total_size1: int, 
    total_size2: int
):
    """保存报告到文件"""
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write("二进制文件对比报告\n")
        f.write("=" * 60 + "\n\n")
        f.write(f"文件 1: {total_size1} 字节\n")
        f.write(f"文件 2: {total_size2} 字节\n\n")
        
        if not diff_blocks:
            f.write("结果：两个文件完全相同\n")
            return
        
        f.write(f"共发现 {len(diff_blocks)} 处差异:\n\n")
        
        for i, block in enumerate(diff_blocks, 1):
            skip_flag = " [跳转超限]" if block.is_skip else ""
            f.write(f"差异 #{i}{skip_flag}\n")
            f.write(f"  文件 1 偏移：0x{block.file1_offset:08x} ({block.file1_offset})\n")
            f.write(f"  文件 2 偏移：0x{block.file2_offset:08x} ({block.file2_offset})\n")
            f.write(f"  差异长度：{block.length} 字节\n")
            
            if block.file1_data:
                f.write(f"  文件 1 数据预览:\n")
                f.write(f"    {format_hex(block.file1_data, block.file1_offset)}\n")
            
            if block.file2_data:
                f.write(f"  文件 2 数据预览:\n")
                f.write(f"    {format_hex(block.file2_data, block.file2_offset)}\n")
            
            f.write("\n")


def main():
    parser = argparse.ArgumentParser(
        description='二进制文件对比工具 - 支持智能跳转同步',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python bin_diff.py file1.bin file2.bin
  python bin_diff.py file1.bin file2.bin -o report.txt
  python bin_diff.py file1.bin file2.bin --max-skip 4096 --min-match 32
        """
    )
    
    parser.add_argument('file1', type=Path, help='第一个二进制文件')
    parser.add_argument('file2', type=Path, help='第二个二进制文件')
    parser.add_argument('-o', '--output', type=Path, help='输出报告文件路径')
    parser.add_argument('--max-skip', type=int, default=8192,
                        help='最大跳转字节数 (默认：8192)')
    parser.add_argument('--min-match', type=int, default=64,
                        help='最小匹配长度 (默认：64，大文件建议增大)')
    parser.add_argument('-q', '--quiet', action='store_true',
                        help='静默模式，只输出摘要')
    
    args = parser.parse_args()
    
    # 验证文件存在
    if not args.file1.exists():
        print(f"错误：文件不存在 - {args.file1}", file=sys.stderr)
        sys.exit(1)
    
    if not args.file2.exists():
        print(f"错误：文件不存在 - {args.file2}", file=sys.stderr)
        sys.exit(1)
    
    # 执行对比
    diff_blocks = compare_binary_files(
        args.file1,
        args.file2,
        max_skip=args.max_skip,
        min_match=args.min_match
    )
    
    # 获取文件大小
    size1 = args.file1.stat().st_size
    size2 = args.file2.stat().st_size
    
    # 输出报告
    if not args.quiet:
        print_report(diff_blocks, size1, size2)
    else:
        # 静默模式只输出摘要
        if diff_blocks:
            print(f"发现 {len(diff_blocks)} 处差异")
        else:
            print("文件完全相同")
    
    # 保存报告
    if args.output:
        save_report(diff_blocks, args.output, size1, size2)
        print(f"\n报告已保存至：{args.output}")
    
    # 返回退出码
    sys.exit(0 if not diff_blocks else 1)


if __name__ == '__main__':
    main()
