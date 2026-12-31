import AppKit
import Foundation

let target = URL(fileURLWithPath: CommandLine.arguments[1],isDirectory:true)
try FileManager.default.createDirectory(at:target,withIntermediateDirectories:true)
for dim in [16,32,128,256,512] {
    for scale in [1,2] {
        let n=dim*scale
        let t=CGFloat(n)/1024
        let path=target.appendingPathComponent("icon_\(dim)x\(dim)" + (scale == 2 ? "@2x" : "") + ".png")
        let pixels=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:n,pixelsHigh:n,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
        let ctx=NSGraphicsContext(bitmapImageRep:pixels)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current=ctx
        ctx.cgContext.scaleBy(x:t,y:t)
        let rect=NSRect(x:100,y:100,width:824,height:824)
        let shape=NSBezierPath(roundedRect:rect,xRadius:194,yRadius:194)
        NSGraphicsContext.saveGraphicsState()
        let shadow=NSShadow()
        shadow.shadowBlurRadius=26
        shadow.shadowOffset=NSSize(width:0,height:-13)
        shadow.shadowColor=NSColor(calibratedWhite:0,alpha:0.29)
        shadow.set()
        NSColor(calibratedRed:0.23,green:0.20,blue:0.6,alpha:1).setFill()
        shape.fill()
        NSGraphicsContext.restoreGraphicsState()
        let grad=NSGradient(colors:[NSColor(calibratedRed:0.60,green:0.53,blue:1,alpha:1),NSColor(calibratedRed:0.308,green:0.244,blue:0.755,alpha:1),NSColor(calibratedRed:0.204,green:0.173,blue:0.53,alpha:1)])!
        grad.draw(in:shape,angle:-45)
        NSColor(calibratedWhite:1,alpha:0.18).setStroke()
        shape.lineWidth=4
        shape.stroke()
        ctx.cgContext.translateBy(x:512,y:512)
        ctx.cgContext.rotate(by:0.155)
        for i in -2...2 {
            let h:CGFloat=[176,342,515,330,188][i+2]
            let y:CGFloat=[-15,-20,9,56,15][i+2]
            let bar=NSBezierPath(roundedRect:NSRect(x:CGFloat(i)*109-32,y:y-h/2,width:64,height:h),xRadius:32,yRadius:32)
            let c=i==1 ? NSColor(calibratedRed:1,green:0.78,blue:0.58,alpha:1):NSColor.white
            c.setFill()
            bar.fill()
        }
        NSGraphicsContext.restoreGraphicsState()
        try pixels.representation(using:.png,properties:[:])!.write(to:path)
    }
}
