import React, { useEffect, useState, useMemo, useRef } from 'react';
import {
  getCoreRowModel,
  useReactTable,
  ColumnDef,
} from '@tanstack/react-table';
import { useVirtualizer } from '@tanstack/react-virtual';
import { fetchTaskResults } from '../services/tasks';

interface PaginatedTableProps {
  taskId: string;
  meta: { name: string; type: string }[];
  rowCount: number;
}

const PAGE_SIZE = 100;
const ROW_HEIGHT = 36;
const HEADER_HEIGHT = 38;
const FOOTER_HEIGHT = 32;
const MAX_DISPLAY_ROWS = 10;

export const VirtualTable: React.FC<PaginatedTableProps> = ({ taskId, meta, rowCount }) => {
  const [dataMap, setDataMap] = useState<Record<number, any[]>>({});
  const fetchingPages = useRef<Set<number>>(new Set());
  const parentRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [containerWidth, setContainerWidth] = useState<number>(0);

  // Measure container width to allow columns to expand proportionally if total width < container
  useEffect(() => {
    if (!containerRef.current) return;
    const updateWidth = () => {
      if (containerRef.current) {
        setContainerWidth(containerRef.current.clientWidth);
      }
    };
    updateWidth();
    const ro = new ResizeObserver(updateWidth);
    ro.observe(containerRef.current);
    return () => ro.disconnect();
  }, []);

  // Calculate dynamic table height matching MUI X Data Grid benchmarks
  let calculatedHeight = '140px';
  if (rowCount > 0) {
    const displayRows = Math.min(rowCount, MAX_DISPLAY_ROWS);
    calculatedHeight = `${HEADER_HEIGHT + (displayRows * ROW_HEIGHT) + FOOTER_HEIGHT + 2}px`;
  }

  // Calculate smart column widths based on column names and types
  const columnConfigs = useMemo(() => {
    return meta.map((col) => {
      const name = col.name;
      const type = (col.type || '').toLowerCase();
      const nLower = name.toLowerCase();
      let width = 150;
      if (
        nLower.includes('timestamp') ||
        nLower.includes('created') ||
        nLower.includes('updated') ||
        nLower.includes('time') ||
        type.includes('time')
      ) {
        width = 220;
      } else if (nLower.includes('id') || nLower.includes('uuid') || nLower.includes('key')) {
        width = 130;
      } else if (
        nLower.includes('desc') ||
        nLower.includes('detail') ||
        nLower.includes('comment') ||
        nLower.includes('message') ||
        nLower.includes('address')
      ) {
        width = 240;
      } else if (
        nLower.includes('price') ||
        nLower.includes('amount') ||
        nLower.includes('total') ||
        nLower.includes('cost') ||
        nLower.includes('quantity')
      ) {
        width = 130;
      } else {
        width = Math.max(130, Math.min(name.length * 11 + 36, 200));
      }
      return { name, type: col.type, width };
    });
  }, [meta]);

  const minTotalWidth = useMemo(() => {
    return columnConfigs.reduce((acc, c) => acc + c.width, 0);
  }, [columnConfigs]);

  // If container is wider than sum of min widths, distribute extra width across columns
  const effectiveColumns = useMemo(() => {
    const available = containerWidth > 0 ? containerWidth - 2 : minTotalWidth;
    if (available > minTotalWidth && minTotalWidth > 0) {
      const scale = available / minTotalWidth;
      return columnConfigs.map((c) => ({
        ...c,
        calculatedWidth: Math.floor(c.width * scale),
      }));
    }
    return columnConfigs.map((c) => ({
      ...c,
      calculatedWidth: c.width,
    }));
  }, [columnConfigs, containerWidth, minTotalWidth]);

  const totalTableWidth = useMemo(() => {
    return effectiveColumns.reduce((acc, c) => acc + c.calculatedWidth, 0);
  }, [effectiveColumns]);

  // TanStack Table columns
  const columns = useMemo<ColumnDef<any>[]>(() => {
    return effectiveColumns.map((col) => ({
      accessorKey: col.name,
      header: col.name,
      size: col.calculatedWidth,
    }));
  }, [effectiveColumns]);

  useReactTable({
    data: [],
    columns,
    getCoreRowModel: getCoreRowModel(),
  });

  // TanStack Virtualizer
  const rowVirtualizer = useVirtualizer({
    count: rowCount,
    getScrollElement: () => parentRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 5,
  });

  const virtualRows = rowVirtualizer.getVirtualItems();

  // Reset scroll and data map on task change to guarantee top anchoring (scrollTop: 0)
  useEffect(() => {
    setDataMap({});
    fetchingPages.current.clear();
    if (parentRef.current) {
      parentRef.current.scrollTop = 0;
      parentRef.current.scrollLeft = 0;
    }
    rowVirtualizer.scrollToOffset(0);
  }, [taskId]);

  // Progressive paging: fetch 100-row chunks based on visible rows
  useEffect(() => {
    if (virtualRows.length === 0 || rowCount === 0) return;

    const startIndex = virtualRows[0].index;
    const endIndex = virtualRows[virtualRows.length - 1].index;

    const startPage = Math.floor(startIndex / PAGE_SIZE);
    const endPage = Math.floor(endIndex / PAGE_SIZE);

    for (let page = startPage; page <= endPage; page++) {
      if (!dataMap[page] && !fetchingPages.current.has(page)) {
        fetchingPages.current.add(page);

        const startRow = page * PAGE_SIZE;
        const endRow = Math.min(startRow + PAGE_SIZE, rowCount);

        fetchTaskResults(taskId, startRow, endRow)
          .then((res) => {
            const mappedRows = res.rows.map((row) => {
              const obj: any = {};
              meta.forEach((col, idx) => {
                obj[col.name] = row[idx];
              });
              return obj;
            });
            setDataMap((prev) => ({ ...prev, [page]: mappedRows }));
          })
          .catch((err) => {
            console.error('Failed to fetch page', page, err);
          })
          .finally(() => {
            fetchingPages.current.delete(page);
          });
      }
    }
  }, [virtualRows, dataMap, taskId, meta, rowCount]);

  return (
    <div
      ref={containerRef}
      className="mui-datagrid-root"
      style={{
        height: calculatedHeight,
        maxHeight: 'min(432px, calc(100vh - 280px))',
        width: '100%',
        transition: 'height 200ms ease',
      }}
    >
      <style>{`
        .mui-datagrid-root {
          border: 1px solid #e0e0e0;
          border-radius: 4px;
          background-color: #ffffff;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
          font-size: 13px;
          display: flex;
          flex-direction: column;
          position: relative;
          overflow: hidden;
          box-sizing: border-box;
          color: #1e293b;
        }
        .mui-datagrid-viewport {
          overflow: auto;
          flex: 1;
          width: 100%;
          position: relative;
          box-sizing: border-box;
          scrollbar-color: #cbd5e1 #f8fafc;
          scrollbar-width: auto;
        }
        .mui-datagrid-column-headers {
          position: sticky;
          top: 0;
          z-index: 10;
          background-color: #f8fafc;
          border-bottom: 1px solid #e0e0e0;
          display: flex;
          box-sizing: border-box;
          user-select: none;
        }
        .mui-datagrid-column-header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          padding: 0 12px;
          font-weight: 600;
          font-size: 12px;
          color: #475569;
          letter-spacing: 0.01em;
          border-right: 1px solid #e2e8f0;
          box-sizing: border-box;
          overflow: hidden;
          white-space: nowrap;
          text-overflow: ellipsis;
          height: 38px;
          background-color: #f8fafc;
          transition: background-color 150ms ease;
        }
        .mui-datagrid-column-header:hover {
          background-color: #f1f5f9;
        }
        .mui-datagrid-column-header-title {
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .mui-datagrid-row {
          position: absolute;
          top: 0;
          left: 0;
          display: flex;
          flex-direction: row;
          border-bottom: 1px solid #f1f5f9;
          box-sizing: border-box;
          transition: background-color 150ms ease;
        }
        .mui-datagrid-row-even {
          background-color: #ffffff;
        }
        .mui-datagrid-row-odd {
          background-color: #fafbfc;
        }
        .mui-datagrid-row:hover {
          background-color: #f1f5f9 !important;
        }
        .mui-datagrid-cell {
          display: flex;
          align-items: center;
          padding: 0 12px;
          font-size: 13px;
          color: #1e293b;
          border-right: 1px solid #f1f5f9;
          box-sizing: border-box;
          overflow: hidden;
          white-space: nowrap;
          text-overflow: ellipsis;
          height: 36px;
        }
        .mui-datagrid-cell-content {
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          width: 100%;
        }
        .mui-datagrid-footer {
          display: flex;
          align-items: center;
          justify-content: space-between;
          padding: 0 14px;
          height: 32px;
          background-color: #f8fafc;
          border-top: 1px solid #e0e0e0;
          font-size: 12px;
          color: #64748b;
          font-weight: 500;
          box-sizing: border-box;
        }
        .mui-datagrid-skeleton {
          height: 16px;
          width: 75%;
          background: #e2e8f0;
          border-radius: 4px;
          animation: mui-pulse 1.5s ease-in-out infinite;
        }
        @keyframes mui-pulse {
          0%, 100% { opacity: 0.6; }
          50% { opacity: 0.3; }
        }
        /* Custom Scrollbar: Soft, light track, subtle rounded thumb, and light arrow buttons */
        .mui-datagrid-viewport::-webkit-scrollbar {
          width: 12px;
          height: 12px;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-track {
          background-color: #f8fafc;
          border-radius: 6px;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-thumb {
          background-color: #cbd5e1;
          border-radius: 6px;
          border: 2px solid #f8fafc;
          transition: background-color 150ms ease;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-thumb:hover {
          background-color: #94a3b8;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-thumb:active {
          background-color: #64748b;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-corner {
          background-color: #f8fafc;
        }

        /* Subtle stepper arrow buttons with lighter, softer triangles */
        .mui-datagrid-viewport::-webkit-scrollbar-button {
          display: block;
          width: 12px;
          height: 12px;
          background-color: #f8fafc;
          background-repeat: no-repeat;
          background-position: center;
          transition: background-color 150ms ease;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-button:hover {
          background-color: #f1f5f9;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-button:active {
          background-color: #e2e8f0;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-button:single-button:vertical:decrement {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='8' viewBox='0 0 8 8'%3E%3Cpolygon points='4,1 7,6 1,6' fill='%2394A3B8'/%3E%3C/svg%3E");
          border-top-left-radius: 4px;
          border-top-right-radius: 4px;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-button:single-button:vertical:increment {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='8' viewBox='0 0 8 8'%3E%3Cpolygon points='1,2 7,2 4,7' fill='%2394A3B8'/%3E%3C/svg%3E");
          border-bottom-left-radius: 4px;
          border-bottom-right-radius: 4px;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-button:single-button:horizontal:decrement {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='8' viewBox='0 0 8 8'%3E%3Cpolygon points='6,1 6,7 1,4' fill='%2394A3B8'/%3E%3C/svg%3E");
          border-top-left-radius: 4px;
          border-bottom-left-radius: 4px;
        }
        .mui-datagrid-viewport::-webkit-scrollbar-button:single-button:horizontal:increment {
          background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='8' viewBox='0 0 8 8'%3E%3Cpolygon points='2,1 7,4 2,7' fill='%2394A3B8'/%3E%3C/svg%3E");
          border-top-right-radius: 4px;
          border-bottom-right-radius: 4px;
        }
      `}</style>

      {/* Virtual Scroll Viewport */}
      <div ref={parentRef} className="mui-datagrid-viewport">
        {/* Sticky Header inside the scroll container for locked horizontal scrolling */}
        <div
          className="mui-datagrid-column-headers"
          style={{ width: `${totalTableWidth}px`, minWidth: '100%' }}
        >
          {effectiveColumns.map((col) => (
            <div
              key={col.name}
              className="mui-datagrid-column-header"
              style={{
                width: `${col.calculatedWidth}px`,
                minWidth: `${col.calculatedWidth}px`,
                maxWidth: `${col.calculatedWidth}px`,
              }}
              title={`${col.name} (${col.type || 'string'})`}
            >
              <span className="mui-datagrid-column-header-title">{col.name}</span>
            </div>
          ))}
        </div>

        {/* Virtual Body */}
        {rowCount === 0 ? (
          <div
            style={{
              height: '68px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#94a3b8',
              fontSize: '13px',
            }}
          >
            No query results found.
          </div>
        ) : (
          <div
            style={{
              height: `${rowVirtualizer.getTotalSize()}px`,
              width: `${totalTableWidth}px`,
              minWidth: '100%',
              position: 'relative',
            }}
          >
            {virtualRows.map((virtualRow) => {
              const page = Math.floor(virtualRow.index / PAGE_SIZE);
              const indexInPage = virtualRow.index % PAGE_SIZE;
              const rowData = dataMap[page]?.[indexInPage];

              return (
                <div
                  key={virtualRow.key}
                  className={`mui-datagrid-row ${
                    virtualRow.index % 2 === 0
                      ? 'mui-datagrid-row-even'
                      : 'mui-datagrid-row-odd'
                  }`}
                  style={{
                    height: `${virtualRow.size}px`,
                    width: `${totalTableWidth}px`,
                    minWidth: '100%',
                    transform: `translateY(${virtualRow.start}px)`,
                  }}
                >
                  {effectiveColumns.map((col) => {
                    const rawVal = rowData ? rowData[col.name] : undefined;
                    const displayVal =
                      rawVal === null || rawVal === undefined
                        ? ''
                        : typeof rawVal === 'object'
                        ? JSON.stringify(rawVal)
                        : String(rawVal);

                    return (
                      <div
                        key={col.name}
                        className="mui-datagrid-cell"
                        style={{
                          width: `${col.calculatedWidth}px`,
                          minWidth: `${col.calculatedWidth}px`,
                          maxWidth: `${col.calculatedWidth}px`,
                        }}
                        title={displayVal}
                      >
                        {rowData ? (
                          <span className="mui-datagrid-cell-content">
                            {displayVal}
                          </span>
                        ) : (
                          <div className="mui-datagrid-skeleton" />
                        )}
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Table Footer */}
      <div className="mui-datagrid-footer">
        <span>{rowCount.toLocaleString()} {rowCount === 1 ? 'row' : 'rows'}</span>
      </div>
    </div>
  );
};

export default VirtualTable;
